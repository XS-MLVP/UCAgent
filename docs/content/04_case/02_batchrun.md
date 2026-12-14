
# 批处理执行

批处理的核心是让一个任务完成后退出，再启动下一个任务；MCP 场景还可以使用 Code Agent 的 Stop hook 自动发送继续或退出提示。每个任务必须使用独立 workspace，避免历史和产物混淆。

## 1. 自动退出

启动 UCAgent 时加入 `--exit-on-completion`（简写 `-eoc`）。Agent 通过验收并成功调用 `Exit` 后，进程会自动退出。

按[普通模式](../01_start/02_normal_mode.md)准备各自的工作区并配置后端，然后串行执行单元测试。以下命令使用 OpenCode：

```bash
set -e
ucagent toffee-ut workspaces/adder Adder --backend opencode --tui --loop --exit-on-completion
ucagent toffee-ut workspaces/mux Mux --backend opencode --tui --loop --exit-on-completion
```

`set -e` 只检查进程退出码。需要在任务通过验收后才运行下一个任务时，使用下方 Make 示例，或在自己的脚本中另行检查阶段状态与实际产物。

## 2. 源码仓库示例

??? note "Make 批处理示例"

    [examples/BatchRun/README.md](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/README.md) 和 [Makefile](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/Makefile) 提供 `api_batch` 与 `mcp_batch` 入口，默认使用 `toffee-ut:ut`。每次执行创建独立批次目录，并检查进程退出码及 `.ucagent/ucagent_info.json` 中的阶段完成与 `Exit` 状态。

## 3. MCP + Hook

MCP 批处理通常有两个终端：

1. 启动 `ucagent toffee-ut <workspace> <DUT>` 时传入 `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human --exit-on-completion`，由客户端通过 MCP 使用验证和文件工具；
2. 在 UCAgent 控制台输入 `mcp_server_status`，等 `state` 为 `ready` 后，将 `endpoint.url` 加上 `/mcp` 作为 Code Agent 的连接地址。每轮停止时由 hook 获取下一条提示。

在当前任务的 workspace 内运行：

```bash
ucagent --hook-message 'continue|quit'
```

`--hook-message` 的格式是 `[config_file.yaml::]continue_key[|stop_key]`：

- 同名环境变量优先于配置中的 `hooks`；`continue` 和 `quit` 是内置键，默认的退出提示为 `/quit`；
- 用 `'/absolute/path/to/config.yaml::my_continue|my_stop'` 显式加载任务的自定义提示词；
- 命令按工作区的任务状态返回提示：运行中返回继续提示，Agent 调用 `Exit` 后返回退出提示，等待人工审核时成功退出且无输出。命令只输出提示词，由客户端的 hook 消费。

在 shell hook 中应正确引用包含空格的提示词；通过 tmux 转发时，显式指定目标 pane。不同 Code Agent 的 hook schema 和 timeout 单位不同，请以客户端文档为准。

Claude Code 的 MCP 添加命令示例（将 `5000` 替换为 `endpoint.port` 的实际值）：

```bash
claude mcp add --transport http ucagent http://127.0.0.1:5000/mcp
```

完整 hook 配置见对应客户端的文档。

## 4. 可靠的批处理检查

每个任务至少记录：

- workspace、DUT、配置文件和 MCP 端口；
- 启动命令、开始/结束时间和退出码；
- `.ucagent/` 状态、测试报告和主要阶段结果；
- 失败任务的日志和下一步动作。

批处理脚本遇到失败时应停止或进入明确的失败队列，不要继续复制半成品覆盖成功结果。重试前先判断是模型/API、测试基础设施、配置还是 DUT 缺陷。

## 5. 排障

- **任务没有自动退出**：确认阶段全部通过、Agent 调用了 `Exit`，并传入了 `--exit-on-completion`。
- **Hook 没有触发**：先单独运行 `ucagent --hook-message 'continue|quit'` 检查输出，再检查客户端 hook 命令、tmux pane 和权限。
- **MCP 连接失败**：核对 `--mcp-server-port`、客户端 `/mcp` 地址、host、防火墙和客户端超时。
- **重复执行覆盖结果**：每个独立任务使用不同的 workspace，分别保存进度和 ToffeeUT 结果（默认位于各自的 `ut_project/results/`）。

先跑通单个任务，再把同一命令放进批处理；需要并行而非串行时，参见[多实例并发执行](01_multirun.md)。
