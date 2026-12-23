
# MCP 接入

MCP（模型上下文协议）让外部 AI 助手调用 UCAgent 提供的工作流工具，例如查询阶段、读写文件和请求检查。先决定由谁启动外部客户端：

1. **命令行后端（推荐）**：用 `--backend=opencode`、`--backend=codex` 等启动 UCAgent。UCAgent 启动 MCP Server、渲染客户端配置并调用外部 Code Agent，通常只需一个终端。
2. **手动双终端**：只启动 UCAgent MCP Server，再在另一个终端手动启动 MCP 客户端，适合调试连接和交互流程。

[LangChain 直连](../02_usage/01_direct.md)在进程内调用工具，不需要额外配置 MCP。

## 前置准备 {#31-前置准备}

先[安装 UCAgent](00_installation.md)，按所用客户端的要求连接模型。以下两种接入方式任选一种。

以下命令从[单任务指南](02_normal_mode.md)的 `Adder/` 输入目录新建任务。预览不会创建任务目录。使用仓库示例时改用 `--source examples/Adder`。其他工作流请使用其启动命令，例如[文档工作流](../03_develop/08_mini_example.md)。

## 使用命令行后端 {#32-使用命令行后端}

先[安装 OpenCode V2 并连接模型](00_installation.md#3-配置模型后端)。没有额外覆盖时，UCAgent 使用 OpenCode 的模型配置。要指定模型，在启动 UCAgent 的终端中执行以下命令，把 `<provider/model>` 整体替换为 `opencode models` 列出的完整 ID：

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="--model <provider/model>"
```

启动单元测试和 OpenCode：

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single \
  --backend opencode --tui --loop
```

托管命令行后端会在第一次调用模型时自动拉起一个带认证的私有 MCP 服务，并替你配好客户端。如果只是打开 TUI、还没跑 `loop` 或 `chat`，这个私有端口不会启动；需要用其他外部客户端手工连接时，按下一节加上 `--mcp-server`。内置客户端的配置模板保存在 `ucagent/core/backends/assets`。

使用 Codex 后端时，UCAgent 按 32 KiB 的 UTF-8 字节预算生成 `AGENTS.md`。超限时先改为引用 DUT 的 README，仍过长则把完整验证指令写入 `.ucagent/verification-instructions.md`，并在入口文件中注明读取路径。启动日志会提示调整前后的大小。

## 手动双终端接入（以 Codex 为例） {#33-手动双终端接入以-codex-为例}

任务正在运行时，先接入它的控制台，用 `mcp_server_status` 查看独立监听服务。尚未启动时输入 `start_mcp_server`，再检查状态。确认没有自动执行正在改写同一批文件后，直接进行终端 B 的连接步骤。

要新建任务，在终端 A 运行以下命令并等待终端 B 连接。

```bash
ucagent toffee-ut workspace Adder --source Adder --agent-mode single \
  --backend codex --no-embed-tools --mcp-server --tui
```

按上述命令启动后，保持终端 A 等待，不要在其中输入 `loop`。Codex 使用终端 B 的登录和模型配置，见 [Codex 文档](https://developers.openai.com/codex/extend/mcp)。

如果需要纯文本控制台，把 `--tui` 换成 `--human`；两个参数都省掉，则只以无界面服务模式启动。只要没有加 `--loop` 或其他执行命令，服务就会安静等待外部客户端连入，不会主动连接或探测主模型；不过如果你显式开启了 embedding 或阶段审核，它们各自的配置仍然要准备好，详见[运行控制](../02_usage/10_runtime_control.md)。

在终端 A 的 TUI 或文本控制台输入 `mcp_server_status`。等 `state` 为 `ready` 后，复制 `endpoint.url`。默认端口 `5000` 被占用或指定了 `--mcp-server-port -1` 时，实际端口可能不同。

在终端 B 编辑 `~/.codex/config.toml`。将 `endpoint.url` 末尾加上 `/mcp` 作为 `url`，例如：

```toml
[mcp_servers.ucagent]
url = "http://127.0.0.1:5000/mcp"
tool_timeout_sec = 600
```

Codex 使用 `url` 配置 streamable HTTP MCP；不需要另写 `transport = "http"`。UCAgent 的测试和编译工具可能运行较久，客户端超时应设置得足够大。

在终端 B 进入本次启动实际分配的任务目录，再启动客户端。下面假设这是空管理根下的第一个任务。

```bash
cd workspace/task-1@Adder@toffee-ut@ut
codex
```

客户端启动后，先让它读取角色和任务信息，再执行当前阶段。例如：

```text
请通过 RoleInfo 获取角色信息，再用 CurrentTips 查看当前阶段。用 UCAgent 的 ReadTextFile 阅读并登记阶段的 reference_files，再按阶段要求完成验证。所有文件操作必须留在当前工作区内。
```

`CurrentTips` 返回的阶段指导与终端 A 的 `current_tips` 一致，就确认连到了目标任务。若找不到工具或阶段不符，核对该任务的实际端口和 `/mcp` 路径，重连并刷新工具列表。执行中暂停时，在终端 A 查看 `task_status`、`current_tips`，修复问题后在客户端输入继续提示。

## 端口、权限与安全 {#34-端口权限与安全}

- single 中，`--mcp-server-no-file-tools` 省略文件操作工具组，仍保留基础 `ReadTextFile`、阶段和已注册的扩展工具。仅在最终工具集合满足工作流要求时可用；客户端原生工具不会计入 MCP 工具集合。
- `--mcp-server` 额外暴露文件操作工具组。`--no-write` 限制 UCAgent 工具的写入；客户端自身的文件工具需单独配置权限。
- 独立监听服务不带认证，默认只绑定在 `127.0.0.1`。如果要从远程连接，请显式指定 `--mcp-server-host` 并在网络层做好访问限制；如果监听在 `0.0.0.0`，远端客户端要把 `endpoint.url` 里的 `127.0.0.1` 换成实际可达的服务端地址，端口和 `/mcp` 路径保持不变。
- 客户端 URL 要与服务端的主机、端口和 `/mcp` 路径匹配；连接失败时先检查 UCAgent 日志和端口占用，再检查客户端配置。

MCP 调用走的是同一个实例的工具和阶段状态，但和 Console / HTTP 接口下达的命令不是一回事，也不会生成运行控制 API 的操作 ID。关于接口分工和取消操作的具体限制，见[运行控制](../02_usage/10_runtime_control.md)。

任务工作流可以通过 `runtime_options.required_mcp_tools` 声明必需工具，MCP 会在启动前按最终过滤后的工具列表做一次预检。如果报错缺工具，优先检查启动开关、`tools.ignore_tools` / `tools.selected_tools` 和插件注册（此时还没走到模型调用）。multi 模式下的 Global/Super 端点各自暴露对应角色的工具，详情见[多 Agent](../02_usage/11_multi_agent.md)。

## 停止与重新启动服务 {#35-停止与重新启动服务}

在 Console 或 TUI 输入 `stop_mcp_server` 可以停掉独立的 MCP 监听服务，用 `mcp_server_status` 查看状态，再用 `start_mcp_server [host] [port]` 重新拉起。停止服务时会断开当前服务的空闲 SSE 通知连接（不影响其他 MCP 实例），同时给正在执行的工具调用留出最多 60 秒收尾；超时还没结束的请求会被取消并记为超时错误。

`stop_mcp_server` 默认等待后台线程最多 5 秒。如果这时还有工具调用没退出，命令会返回 `still shutting down` 并暂不释放服务端口，避免直接起新服务引起冲突；等调用结束后再查状态或重跑一次 `stop_mcp_server` 即可。

用 `cmd_api_start` 启动 CMD API 不影响 MCP。按 `Ctrl+Q` 只离开任务视图，输入 `shutdown` 才会关闭本次执行及其服务。
