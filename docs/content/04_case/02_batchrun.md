
# 批处理执行

要按顺序串行跑多个独立任务，只需给每个任务分配独立工作区，让脚本在前一个进程退出后再拉起下一个。下面介绍 single 任务的自动退出与结果验收。如果下游任务要读取上一个工作流的交付文件，请参考[工作流接力](../02_usage/12_workflow_handoff.md)。

## 1. 自动退出

启动 UCAgent 时加上 `--exit-on-completion`（简写 `-eoc`）。当流程通过验收、Agent 成功调用 `Exit` 后，进程就会自动退出。

在仓库根目录用 Bash 运行下面的脚本，依次用 OpenCode 验证 Adder 和 Mux。`--prepare-only` 会在 `workspace/` 下分配编号，最后一行输出[任务目录](../01_start/02_normal_mode.md)。脚本把这个路径传给启动命令，省略 `--tui` 和 `--human`，用 GNU `timeout` 把每次验证限制在两小时内。

```bash
set -eo pipefail
for dut in Adder Mux; do
  task=$(ucagent toffee-ut workspace "$dut" --source "examples/$dut" --prepare-only | tail -n 1)
  printf 'Task: %s\n' "$task"
  timeout -k 60s 2h ucagent toffee-ut "$task" "$dut" --backend opencode --loop --exit-on-completion
done
```

准备或运行返回非零退出码时，脚本会停止。要继续中断的验证，确认原进程已退出，使用打印的任务目录和对应 DUT 重跑 `timeout` 那条命令。重新执行整个脚本会从 Adder 开始新建任务。若要在上一项通过验收后才启动下一项，还需检查阶段状态与实际产物，见下面的 Make 示例。

## 2. 源码仓库示例

[批处理示例](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/README.md)里的 [Makefile](https://github.com/XS-MLVP/UCAgent/blob/main/examples/BatchRun/Makefile) 提供了 `api_batch` 和 `mcp_batch` 两个入口，默认运行 `toffee-ut:ut`。每次运行都会建立独立的批次目录，并同时检查进程退出码以及 `.ucagent/ucagent_info.json` 中的阶段完成与 `Exit` 状态。

## 3. MCP + Hook

用 MCP 跑批处理通常需要开两个终端：

1. 按第 1 节准备任务。启动 `ucagent toffee-ut <任务目录> <DUT>` 时加上 `--backend blank --no-embed-tools --mcp-server --mcp-server-port -1 --human --exit-on-completion`，让外部客户端通过 MCP 调用验证和文件工具。
2. 在 UCAgent 控制台执行 `mcp_server_status`，等 `state` 变为 `ready` 后，把 `endpoint.url` 拼上 `/mcp` 作为 Code Agent 的连接地址。之后每轮停止时，由客户端的 hook 去拉取下一条提示词。

在当前编号任务目录内运行（例如 `workspace/task-1@Adder@toffee-ut@ut/`）：

```bash
ucagent --hook-message 'continue|quit'
```

`--hook-message` 的参数格式为 `[config_file.yaml::]continue_key[|stop_key]`：

- 同名环境变量优先级高于配置文件里的 `hooks`；`continue` 和 `quit` 是内置键，默认退出提示为 `/quit`。
- 需要使用任务专属提示词时，可以用 `'/absolute/path/to/config.yaml::my_continue|my_stop'` 显式加载。
- 命令会根据当前任务状态输出提示：运行中返回继续提示，Agent 调用 `Exit` 后返回退出提示，等待人工审核时静默退出（退出码为 0 且无输出），由客户端 hook 读取并执行。

注意，这个命令只会读取当前目录下的 `.ucagent/ucagent_info.json`。如果配置了自定义的 `vmanager.progress_file` 或 ToffeeUT 限定阶段，它可能会读到别的任务进度并给出错误的继续提示，这时请直接查看对应任务里的 `task_status` 来判断是否退出。此外，自定义提示必须显式传入配置文件路径，工作区里的 `.ucagent/setting.yaml` 不会自动生效。

在 shell hook 里处理带空格的提示词时注意加引号，通过 tmux 转发时要显式指定目标 pane。不同 Code Agent 的 hook 格式和超时单位各有差异，具体写法请以客户端文档为准。

以 Claude Code 为例，添加 MCP 的命令如下（把 `5000` 换成实际的 `endpoint.port`）：

```bash
claude mcp add --transport http ucagent http://127.0.0.1:5000/mcp
```

完整 hook 配置见对应客户端的文档。

## 4. 可靠的批处理检查

建议为每个任务至少记录以下信息：

- 工作区、目标名、工作流、配置文件和使用的服务端口；
- 启动命令、开始/结束时间和退出码；
- `.ucagent/` 状态、主要阶段结果和交付文件；
- 失败任务的日志和下一步排查动作。

遇到失败时，停止脚本或把该任务转入失败队列，保留好之前成功任务的产物。重试之前先查明是启动失败、运行中断，还是工作流检查发现了问题。

## 5. 排障

- **任务没有自动退出**：确认所有阶段都已通过、Agent 调用了 `Exit`，且启动时传了 `--exit-on-completion`。
- **Hook 没有触发**：先在终端单独跑一遍 `ucagent --hook-message 'continue|quit'` 看看输出是否正常，再排查客户端 hook 命令、tmux pane 和执行权限。
- **MCP 连接失败**：核对 `--mcp-server-port`、客户端填的 `/mcp` 地址、host、防火墙以及客户端超时配置。
- **重复执行覆盖结果**：给每个独立任务分配不同的 workspace，分别保存进度和 ToffeeUT 结果（默认位于各自的 `ut_project/results/`）。

建议先跑通单个任务，再把同一条命令放进批处理脚本；如果需要并行而不是串行，见[多实例并发执行](01_multirun.md)。
