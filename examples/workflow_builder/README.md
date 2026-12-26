
# Workflow Builder

Workflow Builder 根据用户提供的 `input/guide.md` 和 `input/test_input/` 生成可独立运行、评估和增量维护的 UCAgent 业务工作流。

完整文档、快速启动、开发说明和排障经验请从 **[Workflow Builder 文档](../../docs/content/04_case/03_workflow_builder/00_index.md)** 进入。首次使用时，在源码仓库的 `examples/workflow_builder/` 目录执行：

```bash
export UCAGENT_HOME="$(cd ../.. && pwd)"
make configure
make configure-check
make help
```

这里的 `setup.py` 配置 Workflow Builder 自身的本机默认值；生成的工作流有独立的环境配置入口。

## 输入与输出

- 外层工作区默认为本目录下的 `workspace/`，可通过 `WS` 选择其他工作区。
- Make 默认从与工作区同级的 `input/` 目录复制 `guide.md` 和 `test_input/` 到工作区的 `input/`；可用 `INPUT_DIR` 指定原始输入目录。
- 母工作流默认以 `OUT=wfgen` 保存中间规格的历史快照。构建通过 Master 生成编号任务。进入该目录查看 workflow/ 和 wfgen/。评估、审批和增量命令的 WS 选择已停止的构建任务目录，例如 WS=workspace/task-1@workflow@ucagent@yaml。增量结果在新的同级任务目录中。

## 环境变量

推荐先通过 `make configure` 配置本机路径，也可以直接提供环境变量并按本机习惯启用代理：

```bash
export UCAGENT_HOME=/path/to/UCAgent
export UCAGENT_VENV=/path/to/UCAgent/.venv
# 例如在你的机器上通常还需要先运行：
# ucagent_env
# proxy_on
```

默认 Python 为 `$(UCAGENT_VENV)/bin/python`。如果需要覆盖，可以设置：

```bash
export PYTHON=/path/to/python
```

保存的本地配置可以选择导出 HTTP/HTTPS 代理。代理凭据和 Token 不落盘，仍由运行时环境提供。

## 常用命令

```bash
make help
make configure-check
make run
make run_cli
# 以下任务编号以实际输出为准
BUILD_TASK="$PWD/workspace/task-1@workflow@ucagent@yaml"
make WS="$BUILD_TASK" run_eval
make WS="$BUILD_TASK" run_eval_runtime_default
make WS="$BUILD_TASK" run_eval_runtime_inc
make WS="$BUILD_TASK" run_inc
make session
make regression
```

`make run` 会启动 TUI，并默认通过 `--loop --loop-msg "$(RUN_LOOP_MSG)"`
让内部 Agent 自动开始执行，适用于 tmux 监督策略。需要由外部通过 MCP 获取任务并逐步执行时，
使用 `make run RUN_LOOP_ARGS=` 清空自动 loop 参数，适用于 tmux 干预策略。共享观察窗口：

```bash
tmux attach -t ucagent_workflow_builder -r
```

`Ctrl+C` 取消前台操作；输入 `q` 或按 `Ctrl+Q` 退出 TUI 并回到 Console。要关闭实例，使用 `stop`。

## 组件关系

```text
tools/
  workflow_builder
    -> 创建工程骨架、Makefile、基础 config，并从 workflow_spec 直接生成业务 Checker
  workflow_tool_generator
    -> 从 tool spec 生成工具并注册
  workflow_checker_generator
    -> 供 Builder 物化内联 Checker、显式 fixture，也支持后续受控维护
  workflow_config_generator
    -> 从 config spec 生成最终配置，并从 workflow_spec 注入阶段契约
  workflow_guidedoc_generator
    -> 从 GuideDoc spec 生成指导文档并注册
  workflow_child_supervisor
    -> 在独立 tmux 会话中启动、观察和停止长时间运行的子工作流
  workflow_evaluation_control
    -> 校验并原子更新 eval/res JSON、聚合报告、部署显式批准的增量修改
regression
  -> 确定性验证上述生成器
```

生成的子工作流包含自己的迁移入口 `install.py`。

## 评估与增量

`make run_eval` 依次运行 `eval_tools.yaml`、`eval_checkers.yaml`、
`eval_flow.yaml` 和 `eval_env.yaml`，这四个流程只审查源码、配置、文档和
白名单确定性命令，不启动生成工作流。昂贵的运行评估由
`make run_eval_runtime_default` 或 `make run_eval_runtime_inc` 单独选择，
二者共用 `eval_run.yaml`，但一轮只执行一种模式。

构建、评估和增量运行入口会创建并校验工作区根目录的 `eval/`、`res/` 和 `tmp/`。
正式报告按 run 追加到 `eval/*.json`；`res/*.json` 由用户提供专业知识；
评估与增量过程的临时 fixture、日志、候选修改和运行案例放入 `tmp/`。增量流程只处理
`eval/approvals.json` 中明确批准的 finding 或 suggestion。

增量候选放在本轮的 `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`，验证回执放在本轮 `checks/`。部署替换文件之前会把旧版本保存到 `tmp/inc_runs/<run_id>/history/<change_id>/before/<target>`；`tmp/inc_runs/<restore_id>/history/` 保存恢复操作的备份。增量验证对部署后的 `workflow/` 做静态审计和完整 `make check`。批准范围内的失败可继续用新 attempt 修复；超出范围或遇到外部阻塞时写入 `failed` 或 `blocked` 报告并结束，保留已部署版本供复核或恢复。
