
# 串行批处理

从 UCAgent 仓库根目录运行。先按[安装指南](../../docs/content/01_start/00_installation.md)准备单元测试所需的 UCAgent、Toffee、Picker 和 Verilator，并为所选入口配置模型。

```bash
# LangChain 自动执行
make -C examples/BatchRun api_batch

# 启动 MCP，交给外部 Code Agent 执行
make -C examples/BatchRun mcp_batch
```

默认顺序是 Adder、Mux、FSM。每次启动都会在 `examples/BatchRun/output/` 下创建唯一的批次目录，每个 DUT 的工作区、日志和产物保存在自己的子目录中。批次在准备或运行返回非零状态时停止。进程返回零后，脚本还会读取该任务的 `.ucagent/ucagent_info.json`，确认阶段全部完成且已调用 `Exit`，然后才启动下一个 DUT。

`api_batch` 使用 LangChain 自动运行。模型连接可通过 `OPENAI_MODEL`、`OPENAI_API_KEY`、`OPENAI_API_BASE` 或 `CFG` 指定的 UCAgent 配置文件设置。

`mcp_batch` 每次只启动一个任务，并在本机分配空闲端口。在任务控制台输入 `mcp_server_status`，等 `state` 为 `ready` 后，把 `endpoint.url` 加上 `/mcp` 作为外部客户端地址。将客户端工作目录设为当前编号任务目录（如 `<批次目录>/task-1@Adder@toffee-ut@ut/`）。当前任务通过阶段验收并调用 `Exit` 后，切换到下一任务的目录，重新查询地址再连接。外部客户端的 Stop hook 用法见[批处理指南](../../docs/content/04_case/02_batchrun.md)。

```bash
make -C examples/BatchRun api_batch DUTS='Adder Mux' \
  BATCH_OUTPUT=/tmp/ucagent-batches CFG=/absolute/path/to/config.yaml
```

`APPLICATION` 默认 `toffee-ut:ut`，准备和启动使用同一工作流；`PREPARE_OPTIONS` 默认 `{}`。默认的单元测试工作流在准备时只复制输入，编译由工作流完成。`ARGS` 可传递额外的 UCAgent 参数；相对 `CFG` 路径从 `examples/BatchRun/` 解析。任务入口与工作区准备见本目录的 [Makefile](Makefile)。
