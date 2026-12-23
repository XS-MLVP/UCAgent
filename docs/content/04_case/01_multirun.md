
# 多实例并发执行

多个独立任务可以共用一个[管理根](../02_usage/15_workspaces.md)。每个任务有自己的编号目录，分别保存输入、进度和产物。若开启网络服务，请使用不同的监听端口或让系统自动分配。多个 Agent 协作完成同一任务时，见[多 Agent 模式](../02_usage/11_multi_agent.md)。

## 1. 选择运行方式

| 方式 | 模型连接 | 适合场景 |
| --- | --- | --- |
| 直连模型 API | 各实例使用 LangChain 后端 | 本地脚本或 tmux 同时跑多个任务 |
| 命令行后端并发 | 每个实例使用独立 MCP 端口并调用 Code Agent | 需要外部 Agent 的任务 |
| Master | 一个 Master 管理多个子 Agent | 有集中调度、队列和 Web 监控需求 |

并发运行只是把多个任务隔离开，每个任务内部的阶段流转和 Checker 校验逻辑完全不变。

## 2. 用 LangChain 并发执行

以仓库自带的 Adder 和 Mux 为例。打开两个终端，分别进入仓库根目录并[配置 LangChain 模型](../02_usage/01_direct.md#1-配置模型)。每个终端运行一条命令：

```bash
ucagent toffee-ut workspace Adder --source examples/Adder --backend langchain --tui --loop
ucagent toffee-ut workspace Mux --source examples/Mux --backend langchain --tui --loop
```

在空的 `workspace/` 下，若 Adder 先分配到编号，两个任务的产物分别位于：

```text
workspace/task-1@Adder@toffee-ut@ut/ut_project/
workspace/task-2@Mux@toffee-ut@ut/ut_project/
```

并发时分配顺序不固定，请记录实际目录。下面的 OpenCode 和 tmux 示例是另外两种启动方式，每次传入管理根和 `--source` 都会新建任务。要[继续已有任务](../01_start/02_normal_mode.md)，等原进程退出，把命令中的 `workspace` 换成完整任务目录（如 `workspace/task-1@Adder@toffee-ut@ut`），并去掉 `--source` 及其参数。

## 3. MCP/Code Agent 并发

内置命令行后端会在各自的工作区里创建独立的会话目录，并自动分配私有 MCP 端点。运行以下命令前需先安装并配置 OpenCode。

在仓库根目录的两个终端分别执行：

```bash
ucagent toffee-ut workspace Adder --source examples/Adder \
  --backend opencode --tui --loop

ucagent toffee-ut workspace Mux --source examples/Mux \
  --backend opencode --tui --loop
```

如果由外部客户端驱动任务，则用 `--no-loop --override runtime_options.agent_model_enabled=False --no-embed-tools --mcp-server --mcp-server-port -1 --human` 启动每个实例（省略 `--loop`）。接着在各实例控制台输入 `mcp_server_status`，把输出的 `endpoint.url` 加上 `/mcp` 填入各自的客户端即可。详见 [MCP 接入](../01_start/03_mcp_mode.md)。

## 4. 用 tmux 管理会话

可以把每个实例放进单独的 tmux pane 里统一观察：

```bash
tmux new-session -d -s ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspace Adder --source examples/Adder --backend langchain --tui --loop'
tmux split-window -h -t ucagent_multi -c "$PWD" \
  'ucagent toffee-ut workspace Mux --source examples/Mux --backend langchain --tui --loop'

tmux attach-session -t ucagent_multi
```

不要用固定的 `sleep 10` 去猜任务是否就绪，建议通过日志、端口探测或 Agent 状态来确认。停止时先在各自 pane 里终止进程，再关闭 tmux 会话。

### 多个独立的 Global 工作区

在两个终端分别启动后，再到各自对话里指定要验证的源码路径（如 `examples/Adder`），无需手动复制到项目根目录：

```bash
make global GLOBAL_BACKEND=opencode WORKSPACE=workspace_A
make global GLOBAL_BACKEND=opencode WORKSPACE=workspace_B
```

每个根目录拥有自己的 `.ucagent/`、`global/`、`task-*/` 和 `log/`；停止 A 不影响 B，各项目可以分别拥有 `task-1`。使用原 workspace 是续跑原项目，不是另建独立项目。完整规则见[任务工作区](../02_usage/15_workspaces.md)。

## 5. Master 多任务

一个 Master 展示同一管理根下的任务。不同管理根分别启动 Master。**Launch** 可以选择外部来源目录或上传输入文件，任务仍保存在当前管理根。

需要统一排队时，从 **Launch** 提交任务。Single 可以使用本地进程、Docker、Docker Swarm 或 Kubernetes，Multi 使用本地进程。达到 `management.max_task_count` 上限后，新提交的任务进入等待队列。上面直接从 CLI 启动的 Single 可以在同根 Master 查看，不经过该队列。详见 [Master 模式](../01_start/04_master_mode.md)和 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 6. 排障

- **端口冲突**：为每个 MCP Server 指定不同的 `--mcp-server-port`，或传 `-1` 自动选端口，再把实际端口填进客户端配置。
- **产物互相覆盖**：排查 workspace、`--output`、`.ucagent/` 和客户端配置目录是否做到了彼此隔离。
- **任务停在等待**：查看 Master 的并发上限和 Launch Queue；如果是直接启动的实例，检查对应进程、日志以及模型 API 是否触发了限流。
- **客户端无法连接**：确认 UCAgent 启动时带上了正确的 MCP 参数、客户端连接的是 `/mcp` 端点，且 host/port 与权限设置一致。

批处理和 Hook 驱动的无人值守流程见[批处理执行](02_batchrun.md)。
