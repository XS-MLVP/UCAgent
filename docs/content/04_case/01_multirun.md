
# 多实例并发执行

同时验证多个 DUT 时，为每个实例分配独立的 workspace、状态目录和监听端口，避免共享 `.ucagent/`、`ut_project/` 或 MCP 端口。

## 1. 选择运行方式

| 方式 | 模型连接 | 适合场景 |
| --- | --- | --- |
| 普通模式并发 | 每个 UCAgent 使用 LangChain 后端 | 本地脚本或 tmux 同时跑多个任务 |
| 命令行后端并发 | 每个实例使用独立 MCP 端口并调用 Code Agent | 需要外部 Agent 的任务 |
| Master | 一个 Master 管理多个子 Agent | 有集中调度、队列和 Web 监控需求 |

多实例只是把任务拆开，不会改变单个任务的阶段和 Checker 语义。

## 2. 普通模式：独立 workspace

按[普通模式](../01_start/02_normal_mode.md)为每个 DUT 准备独立的单元测试工作区，并配置 LangChain 使用的模型：

```text
workspaces/
├── adder/
│   └── Adder/          # RTL 与规格
└── mux/
    └── Mux/
```

分别启动：

```bash
ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop
ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop
```

每个任务写入自己的 `ut_project/`。生产脚本应记录每个任务的 PID、日志路径和退出码。

## 3. MCP/Code Agent 并发

内置命令行后端在各自的工作区内创建独立的会话目录，并自动分配私有 MCP 端点。以下命令需要已安装并配置 OpenCode。

示例：

```bash
ucagent toffee-ut workspaces/adder Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspaces/mux Mux \
  --backend opencode --tui --loop
```

如果由外部客户端驱动任务，使用 `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human` 启动每个实例，省略 `--loop`。在各实例的控制台输入 `mcp_server_status`，将对应的 `endpoint.url` 加上 `/mcp` 后交给各自的客户端。参见 [MCP 接入](../01_start/03_mcp_mode.md)。

## 4. 用 tmux 管理会话

可以把每个实例放到一个 tmux pane：

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/adder Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspaces/mux Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

不要依赖固定的 `sleep 10` 判断任务是否就绪；用日志、端口检查或 Agent 状态确认。需要停止时先在 pane 中终止对应进程，再关闭 tmux 会话。

### 多个独立 Global 项目

在两个终端分别启动，再在各自对话中指定要验证的源码（如 `examples/Adder`），无需手动复制到项目根：

```bash
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_A
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

每个根目录拥有自己的 `.ucagent/`、`output/` 和 `log/`；停止 A 不影响 B，各项目可以分别拥有 `task-000001`。使用原 workspace 是续跑原项目，不是另建独立项目；只改输出根不能绕过同项目控制锁。完整规则见[项目工作区](../02_usage/15_workspaces.md)。

## 5. Master 多任务

通过 **Projects** 登记独立的 single/multi 项目根，分别启动、恢复或停止项目；项目入口当前使用本地进程。需要上传准备 DUT 或选择容器执行器时，再使用下面的 **Launch** 流程。

任务数量较多时，启动一个 Master，让 Launch 页面为每个任务创建独立 workspace，并按 `process`、Docker、Docker Swarm 或 Kubernetes 拉起子 Agent。Master 的 `master_api.max_task_count` 控制同时运行的任务数，超出后进入等待队列。

Master 适合集中查看状态和日志；任务仍应使用独立的输出、端口和客户端配置。详见 [Master 模式](../01_start/04_master_mode.md) 和 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 6. 排障

- **端口冲突**：为每个 MCP Server 指定不同的 `--mcp-server-port`，或使用 `-1` 自动选择端口，并把实际端口写入客户端配置。
- **产物互相覆盖**：检查 workspace、`--output`、`.ucagent/` 和客户端配置目录是否独立。
- **任务停在等待**：查看 Master 的并发上限和 Launch Queue；普通模式则检查进程、日志和模型 API 限流。
- **客户端无法连接**：确认 UCAgent 已启动对应 MCP 参数，客户端使用 `/mcp` 端点，且 host/port 与权限一致。

批处理和 Hook 驱动的无人值守流程见[批处理执行](02_batchrun.md)。
