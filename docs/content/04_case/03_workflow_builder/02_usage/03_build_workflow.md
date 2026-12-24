
# 工作流构建完整使用

## 启动前

```bash
BUSINESS_ROOT="$HOME/work/ucagent_tasks/docx"
WS="$BUSINESS_ROOT/workspace"
cd ~/work/UCAgent/examples/workflow_builder
make configure-check
make help
test -f "$BUSINESS_ROOT/input/guide.md"
test -d "$BUSINESS_ROOT/input/test_input"
```

启动前先确认同一工作区没有正在运行的构建、评估或增量进程。并行构建时，每个实例使用独立的 `WS` 和 tmux 会话，并分别指定不同的 `MCP_SERVER_PORT`，或者都传 `MCP_SERVER_PORT=-1` 自动分配。`run` 默认显式指定 `127.0.0.1:5000`，端口被占用时会启动失败。在 TUI 输入 `mcp_server_status`，等 `state` 变成 `ready` 后，用 `endpoint.url` 拼上 `/mcp` 连接客户端。

## tmux 监督策略

监督模式下，UCAgent 内部 Agent 会自动 loop。你或外部 Agent 只需观察 TUI，遇上连续失败再排查原因，只改母工作流里确实有问题的规则，然后重启或续跑。入口：

```bash
make WS="$WS" run
```

默认 `RUN_LOOP_ARGS` 包含 `--loop --loop-msg`。Builder 的 `session` 会替换同名会话，向内层 Make 传递 `WS`、`WFB_WORKSPACE`、`INPUT_DIR`、`OUT` 和 MCP 监听地址及端口。需临时覆盖循环参数时，在 tmux 内直接执行上述命令。判断进度时结合 TUI 工具调用、文件时间戳和阶段失败次数。

## tmux 干预策略

干预策略关闭默认自动循环，由外部 Agent 通过 MCP 获取 `RoleInfo`、`Status` 和 `CurrentTips`，完成当前阶段。入口：

```bash
make WS="$WS" run RUN_LOOP_ARGS=
```

接管时依然要按阶段任务和 Checker 走，不能绕过流程直接替整个业务工作流把所有文件写完。这种方式适合用来排查在 TUI 里看不出头绪的阶段失败，不适合长期替代工作流运行。

## 历史与续跑

用相同工作区执行 `run`，从 `.ucagent/` 续跑。`run_cli` 传入 `--no-history`，跳过旧进度但仍会写入新进度。评估在隔离副本中运行，保留主任务进度。每次完成评估后追加本次报告，证据归档到 `tmp/eval_evidence/`。自动目标要求本次完成回执和零退出码。`make clean` 会删除 `.ucagent/` 和生成的 `workflow/`。如需保留构建进度，先备份这些目录。

如果需求或中心 spec 已发生不兼容变化，旧阶段进度可能不再适用。保留原工作区的报告和计划，另用干净的工作区重建。

## 失败诊断顺序

1. 读取当前阶段名、失败次数和完整 Checker 消息。
2. 查看实现计划对应阶段的“问题与处理”。
3. 比较 reference/output 文件是否存在、是否为具体文件、路径是否规范化。
4. 检查 Agent 是否误解格式、反复运行同一命令或读取过多无关文档。
5. 确认是母规则问题后，修改公共源而不是只修工作区副本。
6. 运行相关确定性回归，再从当前阶段续跑。

模型流式异常和业务 Checker 失败要分开看。`incomplete chunked read` 说明模型响应流半路断了，但如果在上下文很大的阶段频繁出现，也要顺手查一下单次请求是不是太大、代理或服务端有没有限制，别武断归为单一原因。

## 完成验收

主流程结束后核对设计与产物的对应关系、工具和 Checker 注册、文档及示例。执行以下命令检查生成工作流，已配置时可省略第一条：

```bash
make -C "$WS/workflow" configure
make -C "$WS/workflow" configure-check
make -C "$WS/workflow" check
make -C "$WS/workflow" check_example
```

只要命令失败，构建就不算通过。不要由监督者手改产物凑过测试，要回去修正母工作流并用新一轮运行验证。

## 环境启动方式

要保存配置，在 Builder 目录运行 `make configure`。临时运行可以绕过保存的配置，显式给出源码、Python 和 `WS`，例如：

```bash
make LOCAL_CONFIG=/dev/null UCAGENT_HOME="$HOME/work/UCAgent" \
  PYTHON="$HOME/work/UCAgent/.venv/bin/python" WS="$WS" run
```

未显式设置 `PYTHON` 时，它默认取 `$UCAGENT_VENV/bin/python`。Builder 与生成工作流的本机设置各自独立，见[评估前提](../01_quickstart/02_evaluate_workflow.md#评估前提)。Builder 不调用自定义 shell 函数；在启动 Make 的终端中确认模型凭据和所需代理已配置。

## 监督频率和干预阈值

正常阶段大约每两分钟看一次当前阶段、失败次数、最近调用和产物变化就行。偶尔失败一次通常由 Agent 自己修复；同一根因连着失败三次就可以开始定向排查；五次以上或长时间没有状态变化就属于明显异常了。这些阈值不是死板的终止线——耗时长的生成阶段本来就合理，前提是看得到工具调用或文件变化作为证据。

干预前先留好 TUI 最后的输出和任务状态。通过 MCP 接管时先调用 `RoleInfo`，只处理当前阶段并通过同样的 Checker 验收。重启前确认一下，改过的规则和保留下来的阶段进度是否还能对得上。

## 质量与恢复

验收时重点看实现计划是不是比用户需求更具体、workflow build spec 是否闭合、开发者文档有没有引用真实业务源码，以及 config 是否做完了 placeholder 和引用自审。跑得快不代表质量过关。

停止实例时在 Console/TUI 输入 `shutdown`，等待清理和进程退出；SIGINT 只请求暂停或取消，退出 TUI 也不会停掉后台任务。模型流异常如果会自动 retry，可以继续观察；进程退出后保留 `.ucagent` 供重启使用。恢复时先核对 saved stage index，不要盲目加上 `--no-history`。
