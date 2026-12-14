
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

确认同一工作区没有其他构建、评估或增量进程。并行构建时，每个实例使用独立的 `WS` 和 tmux 会话，并分别指定不同的 `MCP_SERVER_PORT`，或都传 `MCP_SERVER_PORT=-1` 自动分配。`run` 默认显式指定 `127.0.0.1:5000`，端口被占用时启动会失败。在 TUI 输入 `mcp_server_status`，等 `state` 为 `ready` 后，用 `endpoint.url` 加 `/mcp` 连接客户端。

## tmux 监督策略

监督策略让 UCAgent 内部 Agent 自动 loop。用户或外部 Agent 观察 TUI，连续失败时检查原因，只修改母工作流中真正有问题的规则，然后重启或续跑。入口：

```bash
make WS="$WS" run
```

默认 `RUN_LOOP_ARGS` 包含 `--loop --loop-msg`。Builder 的 `session` 会替换同名会话，向内层 Make 传递 `WS`、`WFB_WORKSPACE`、`INPUT_DIR`、`OUT` 和 MCP 监听地址及端口。需临时覆盖循环参数时，在 tmux 内直接执行上述命令。判断进度时结合 TUI 工具调用、文件时间戳和阶段失败次数。

## tmux 干预策略

干预策略关闭默认自动循环，由外部 Agent 通过 MCP 获取 `RoleInfo`、`Status` 和 `CurrentTips`，完成当前阶段。入口：

```bash
make WS="$WS" run RUN_LOOP_ARGS=
```

干预者仍必须遵循阶段任务和 Checker，不能绕过流程直接替整个业务工作流生成所有文件。适合定位难以从 TUI 理解的阶段失败，不适合长期代替工作流运行。

## 历史与续跑

用相同工作区执行 `run`，从 `.ucagent/` 续跑。`run_cli` 传入 `--no-history`，跳过旧进度但仍会写入新进度。评估入口会重建 `.ucagent/`，`make clean` 会删除 `.ucagent/` 和生成的 `workflow/`。如需保留构建进度，先备份这些目录。

如果需求或中心 spec 已发生不兼容变化，旧阶段进度可能不再适用。保留原工作区的报告和计划，另用干净的工作区重建。

## 失败诊断顺序

1. 读取当前阶段名、失败次数和完整 Checker 消息。
2. 查看实现计划对应阶段的“问题与处理”。
3. 比较 reference/output 文件是否存在、是否为具体文件、路径是否规范化。
4. 检查 Agent 是否误解格式、反复运行同一命令或读取过多无关文档。
5. 确认是母规则问题后，修改公共源而不是只修工作区副本。
6. 运行相关确定性回归，再从当前阶段续跑。

网络流式异常与业务 Checker 失败必须分开。`incomplete chunked read` 表示模型响应流没有完整结束，但频繁在大上下文阶段出现时也应检查一次请求是否过大、代理和服务端限制，不能简单认定唯一原因。

## 完成验收

主流程结束后核对设计与产物的对应关系、工具和 Checker 注册、文档及示例。执行以下命令检查生成工作流，已配置时可省略第一条：

```bash
make -C "$WS/workflow" configure
make -C "$WS/workflow" configure-check
make -C "$WS/workflow" check
make -C "$WS/workflow" check_example
```

如果命令失败，构建不能算成功。不要由监督者手工修产物后宣称工作流本身已经通过测试；需要修正母工作流并用新运行验证。

## 环境启动方式

要保存配置，在 Builder 目录运行 `make configure`。临时运行可以绕过保存的配置，显式给出源码、Python 和 `WS`，例如：

```bash
make LOCAL_CONFIG=/dev/null UCAGENT_HOME="$HOME/work/UCAgent" \
  PYTHON="$HOME/work/UCAgent/.venv/bin/python" WS="$WS" run
```

未显式设置 `PYTHON` 时，它默认取 `$UCAGENT_VENV/bin/python`。Builder 与生成工作流的本机设置各自独立，见[评估前提](../01_quickstart/02_evaluate_workflow.md#评估前提)。Builder 不调用自定义 shell 函数；在启动 Make 的终端中确认模型凭据和所需代理已配置。

## 监督频率和干预阈值

正常阶段每两分钟查看阶段、失败数、最近调用和产物变化。一次失败通常让 Agent自修；连续三次同根因可开始定向检查；五次以上或长时间无状态变化属于明显异常。阈值不是机械终止条件，长转换可以合理，但必须有工具或文件证据。

干预前保存 TUI 最后输出和任务。MCP 接管时先调用 `RoleInfo`，只完成当前阶段并接受相同的 Checker 验收。重启时先确认修改后的规则与保留的阶段进度是否兼容。

## 质量与恢复

审查实现计划是否比用户需求更具体、workflow build spec 是否闭合、开发者文档是否引用真实业务源码、config 是否完成 placeholder 和引用自审。速度不是质量证据。

停止实例时在 Console/TUI 输入 `shutdown`，等待清理和进程退出；SIGINT 只请求暂停或取消，退出 TUI 也不停止任务。模型流异常若自动 retry，可以继续观察；进程退出后保留 `.ucagent` 重启。恢复时先确认 saved stage index，不应自动加 `--no-history`。
