
# 多实例并发执行

需要同时跑多个独立任务时，给每个实例分配单独的工作区，避免进度和产物互相覆盖；如果开启了网络服务，也要用不同的监听端口或让系统自动分配。如果是多个 Agent 协作完成同一个任务，见[多 Agent 模式](../02_usage/11_multi_agent.md)。

## 1. 选择运行方式

| 方式 | 模型连接 | 适合场景 |
| --- | --- | --- |
| 直连模型 API | 各实例使用 LangChain 后端 | 本地脚本或 tmux 同时跑多个任务 |
| 命令行后端并发 | 每个实例使用独立 MCP 端口并调用 Code Agent | 需要外部 Agent 的任务 |
| Master | 一个 Master 管理多个子 Agent | 有集中调度、队列和 Web 监控需求 |

并发运行只是把多个任务隔离开，每个任务内部的阶段流转和 Checker 校验逻辑完全不变。

## 2. 用 LangChain 并发执行

下面用两个 ToffeeUT 任务演示。先按[单任务指南](../01_start/02_normal_mode.md)分别准备好两个工作区，并[配置 LangChain 模型](../02_usage/01_direct.md#1-配置模型)：

```text
workspaces/
├── adder/
│   └── Adder/          # RTL 与规格
└── mux/
    └── Mux/
```

在两个终端里各跑一条命令：

```bash
ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop
ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop
```

每个任务都会写入各自的 `ut_project/`。如果是脚本批量调度，建议记录好每个任务的 PID、日志路径和退出码，方便后续排查。

## 3. MCP/Code Agent 并发

内置命令行后端会在各自的工作区里创建独立的会话目录，并自动分配私有 MCP 端点。运行以下命令前需先安装并配置 OpenCode。

沿用第 2 节的两个工作区，在两个终端分别执行：

```bash
ucagent toffee-ut workspaces/adder Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspaces/mux Mux \
  --backend opencode --tui --loop
```

如果由外部客户端驱动任务，则用 `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human` 启动每个实例（省略 `--loop`）。接着在各实例控制台输入 `mcp_server_status`，把输出的 `endpoint.url` 加上 `/mcp` 填入各自的客户端即可。详见 [MCP 接入](../01_start/03_mcp_mode.md)。

## 4. 用 tmux 管理会话

可以把每个实例放进单独的 tmux pane 里统一观察：

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

不要用固定的 `sleep 10` 去猜任务是否就绪，建议通过日志、端口探测或 Agent 状态来确认。停止时先在各自 pane 里终止进程，再关闭 tmux 会话。

### 多个独立 Global 项目

在两个终端分别启动后，再到各自对话里指定要验证的源码路径（如 `examples/Adder`），无需手动复制到项目根目录：

```bash
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_A
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

两个根目录各有自己的 `.ucagent/`、`output/` 和 `log/`，各自独立运行、互不影响（甚至都可以从 `task-000001` 开始编号）。注意，复用同一个 workspace 会续跑原项目并受同一把项目控制锁约束，只改输出路径并不能变成两个独立项目。完整规则见[项目工作区](../02_usage/15_workspaces.md)。

## 5. Master 多任务

通过 **Projects** 可以登记独立的 single/multi 项目根，分别执行启动、恢复或停止（项目入口当前使用本地进程）。如果需要上传准备 DUT 或选择容器执行器，再使用下面的 **Launch** 流程。

任务数量较多时，可以起一个 Master，让 Launch 页面为每个任务自动创建独立 workspace，并按 `process`、Docker、Docker Swarm 或 Kubernetes 拉起子 Agent。并发上限由 Master 的 `master_api.max_task_count` 控制，超出的任务会进入等待队列。

Master 适合集中查看所有任务的状态和日志，但每个任务仍然需要独立的输出路径、端口和客户端配置。详见 [Master 模式](../01_start/04_master_mode.md) 和 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 6. 排障

- **端口冲突**：为每个 MCP Server 指定不同的 `--mcp-server-port`，或传 `-1` 自动选端口，再把实际端口填进客户端配置。
- **产物互相覆盖**：排查 workspace、`--output`、`.ucagent/` 和客户端配置目录是否做到了彼此隔离。
- **任务停在等待**：查看 Master 的并发上限和 Launch Queue；如果是直接启动的实例，检查对应进程、日志以及模型 API 是否触发了限流。
- **客户端无法连接**：确认 UCAgent 启动时带上了正确的 MCP 参数、客户端连接的是 `/mcp` 端点，且 host/port 与权限设置一致。

批处理和 Hook 驱动的无人值守流程见[批处理执行](02_batchrun.md)。
