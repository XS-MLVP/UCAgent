
## 多UCAgent并发执行

### API 方式

同一管理根下可以并行执行多个编号任务。需要独立的 Global 控制器时，给每个控制器指定不同的管理根。CLI 省略 workspace 时默认使用 `./workspace`。并行启动、日志和恢复规则见[多实例教程](../../docs/content/04_case/01_multirun.md)与[任务工作区](../../docs/content/02_usage/15_workspaces.md)。

从仓库根目录运行。先在各终端按[模型 API 配置](../../docs/content/02_usage/01_direct.md#1-配置模型)设置 `OPENAI_MODEL`、`OPENAI_API_BASE` 和 `OPENAI_API_KEY`，再分别启动两个任务：

```bash

# 第一个命令行窗口
ucagent toffee-ut workspace Adder --source examples/Adder --backend langchain --tui --loop

# 第二个命令行窗口
ucagent toffee-ut workspace Mux --source examples/Mux --backend langchain --tui --loop

```

### MCP 模式 + Code Agent

使用外部 Code Agent 时，令每个服务监听自己的端口。还可以使用内置命令行后端自动管理客户端，详见[多实例并发执行](../../docs/content/04_case/01_multirun.md)。

在仓库根目录分别执行：

```bash
# 终端 1
make test_Adder WORKSPACE=workspace/multirun/adder LOOP= ARGS='--no-loop --override runtime_options.agent_model_enabled=False --mcp-server-port -1'
# 终端 2
make test_Mux WORKSPACE=workspace/multirun/mux LOOP= ARGS='--no-loop --override runtime_options.agent_model_enabled=False --mcp-server-port -1'
```

在每个任务的控制台输入 `mcp_server_status`。等 `state` 为 `ready` 后，将该任务的 `endpoint.url` 加上 `/mcp` 作为客户端地址，并把客户端工作目录设为对应的编号任务目录，例如 `workspace/multirun/adder/task-1@Adder@toffee-ut@ut/`。

停止服务并备份结果后，在仓库根目录用任务 ID 清理对应任务，例如 `make clean_task-1 WORKSPACE=workspace/multirun/adder`。每个 `WORKSPACE` 管理根独立编号任务。

```bash
make clean_task-1 WORKSPACE=workspace/multirun/adder
make clean_task-1 WORKSPACE=workspace/multirun/mux
```

本目录的 [Makefile](Makefile) 也提供 tmux/iFlow 示例。两个启动目标都保留已有工作区。`api_mul` 默认在 `examples/MultiRun/output/api/` 下创建两个编号任务，`MULTIRUN_ROOT` 可另选相对于仓库根目录的管理根。`mcp_mul` 默认在 `examples/MultiRun/output/mcp/` 下提交一个 Adder 任务，可用 `MCP_ROOT` 指定管理根。请先安装 tmux 和 npx，在 `~/.iflow/settings.json` 配置一个本机 `/mcp` 服务。示例按本次任务和执行编号等待 MCP 就绪，仅将该服务名和实际地址写入任务目录的 `.iflow/settings.json`。启动后在 iFlow 窗口发送验证指令。

默认等待 120 秒，排队也计入等待时间。可用 `make -C examples/MultiRun mcp_mul MCP_TIMEOUT=300` 延长等待。超时或启动失败时，示例请求停止本次执行。

停止示例并备份结果后，在仓库根目录执行 `make -C examples/MultiRun clean`，只删除 `examples/MultiRun/output/`。如果 `MULTIRUN_ROOT` 指向该目录以外的位置，请按上面的方式用 `WORKSPACE` 和任务编号单独清理。

### 单个工作区内并行执行测试

单元测试中，用 `--override runtime_options.ut_workers=2` 为 `RunToffee` 配置 2 个 pytest worker；Python 环境需要安装 [pytest-xdist](https://pytest-xdist.readthedocs.io/en/stable/)。
