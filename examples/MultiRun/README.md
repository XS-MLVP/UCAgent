
## 多UCAgent并发执行

### API 方式

在API模式下，不同workspace下的UCAgent是独立的，因此不同任务可以在多个终端同时运行。CLI 省略 workspace 时统一使用 `./workspace`，不要在多个终端重复省略路径来创建新项目。single/multi 和 Web Projects 的并行启动、日志和恢复规则见[多实例教程](../../docs/content/04_case/01_multirun.md)与[项目工作区](../../docs/content/02_usage/15_workspaces.md)。

从仓库根目录运行。先在各终端按[普通模式](../../docs/content/01_start/02_normal_mode.md)配置 `OPENAI_MODEL`、`OPENAI_API_BASE` 和 `OPENAI_API_KEY`，再准备并启动各自的任务：

```bash

# 第一个命令行窗口
ucagent prepare-workspace --application toffee-ut:ut --source examples/Adder --workspace workspace_A --dut Adder
ucagent toffee-ut workspace_A Adder --backend langchain --tui --loop

# 第二个命令行窗口
ucagent prepare-workspace --application toffee-ut:ut --source examples/Mux --workspace workspace_B --dut Mux
ucagent toffee-ut workspace_B Mux --backend langchain --tui --loop

```

### MCP 模式 + Code Agent

使用外部 Code Agent 时，令每个服务监听自己的端口。还可以使用内置命令行后端自动管理客户端，详见[多实例并发执行](../../docs/content/04_case/01_multirun.md)。

在仓库根目录分别执行：

```bash
# 终端 1
make test_Adder CWD=workspace/multirun/adder BACKEND=blank LOOP= ARGS='--mcp-server-port -1'
# 终端 2
make test_Mux CWD=workspace/multirun/mux BACKEND=blank LOOP= ARGS='--mcp-server-port -1'
```

在每个任务的控制台输入 `mcp_server_status`。等 `state` 为 `ready` 后，将该任务的 `endpoint.url` 加上 `/mcp` 作为客户端地址，并把客户端工作目录设为对应的 workspace。

停止服务并备份结果后，在仓库根目录用启动时的 `CWD` 分别清理项目。省略 `CWD` 会选中标准工作区 `workspace/Adder` 或 `workspace/Mux`。

```bash
make clean_Adder CWD=workspace/multirun/adder
make clean_Mux CWD=workspace/multirun/mux
```

本目录的 [Makefile](Makefile) 保留了旧的 tmux/iFlow 示例 `api_mul` 和 `mcp_mul`。两者都会先运行仓库级 `make clean`，尝试删除 `MULTI_WORKSPACE`（默认 `workspace`）及清理开发缓存，不能用于共享工作树或并发重启。`mcp_mul` 还依赖 `~/.iflow/settings.json` 的原始 MCP 端口为 `5000`，通过 `npx` 启动 iFlow。

### 单个工作区内并行执行测试

单元测试中，用 `--override runtime_options.ut_workers=2` 为 `RunToffee` 配置 2 个 pytest worker；Python 环境需要安装 [pytest-xdist](https://pytest-xdist.readthedocs.io/en/stable/)。
