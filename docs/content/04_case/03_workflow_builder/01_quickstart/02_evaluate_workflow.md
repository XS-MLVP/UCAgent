
# 启动评估工作流

下文假设构建任务编号为 task-1，增量任务编号为 task-2。请替换为 Master 实际输出的目录。评估时选择已停止的构建任务。

评估流程用来独立审查已经生成的业务工作流。静态评估只读取 `workflow/` 并运行白名单里的确定性检查；如果想真正跑通整套子工作流，再单独选择运行评估。

## 评估前提

首次评估前，确认已完成 [Builder 环境配置](00_overview.md#环境配置)和[生成工作流的本机配置](01_build_workflow.md#6-构建结束后的检查)。前者保存在 `.workflow_builder/local.mk`，后者在生成工程的 `.workflow/local/environment.yaml`。在新终端中先设置本机路径，已导出时沿用已有值：

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
make configure-check
make -C "$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow" configure-check
```

先确认 Builder 本身的检查通过。如果生成工程配置失败，把日志和退出码留下来，后面环境评估用得上。静态评估只跑白名单里的检查目标，运行评估则会按模式启动生成工程的 `run_tui` 或 `run_inc_tui`。

评估使用隔离副本。通过校验后，评估记录追加到选定任务目录。

## 分项运行

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_tools
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_checkers
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_flow
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_env
```

四项职责分别是：

- `eval_tools`：存在性、UCAgent 注册语法、可调用性、错误结构和业务需求覆盖。
- `eval_checkers`：源码、`do_check` 的 docstring、构造参数、注册一致性、真实生产链与正反测试夹具。
- `eval_flow`：`config.yaml`、`config/inc.yaml` 等流程配置、阶段衔接、引用与输出文件、指导文档和用户文档。
- `eval_env`：生成工作流的 Makefile、`setup.py`、shell、依赖、路径、端口和迁移能力。

也可以顺序运行并聚合：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval
```

## 运行评估

只有静态检查无法回答“实际流程是否卡住或产物是否可用”时，才选择：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_runtime_default
```

增量运行模式使用 `run_eval_runtime_inc`。两者分别以 `default` 或 `inc` 模式跑一遍生成工作流中的 `input/example/`，结果写进同一个 `eval/run_report.json`。注意，运行评估会让生成工作流实际执行目标并产生运行状态和业务输出，它和用来修复生成工作流本身的 `run_inc` 不是同一个入口。

## 读取结果

报告位于构建工作区的 `eval/`，聚合命令为：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" aggregate_eval
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
```

一条有效的 finding 包含稳定 ID、严重程度、涉及对象、证据、影响和修复建议，保存在对应的评估 run 里。会导致 UCAgent 无法启动、流程卡死、错误部署或破坏正式文件的问题优先级最高；需求没满足却报成成功，同样属于高风险。

![评估工作流运行界面](../resource/evaluation_workflow_running.png)

## 失败判断

评估 Agent 自己连续报错，不一定代表被评估的工作流有问题。先分清楚是写报告的工具参数错了、参考文件太多撑爆上下文、网络流中断、评估指导冲突，还是确实挖出了工作流缺陷。只有附带源码或确定性命令证据的结论，才放进审批流程。

## 各分项的最小证据

| 分项 | 至少应提供的证据 |
| --- | --- |
| tools | spec、源码入口、注册记录、一次正常调用和一次失败调用 |
| checkers | spec、类和 `do_check` 的 docstring、构造参数、阶段绑定、真实生产者产物和可达反例 |
| flow | 变量定义与使用、阶段输入输出映射、具体 reference 文件、GuideDoc |
| env | Make 变量传递、setup check、依赖声明、路径和端口检查 |

做评估时，别因为源文件长就只搜个类名敷衍，也不要为了求全一次性通读所有组件。每次盯一个目标，先读索引和直接依赖，把证据写进报告再进入下一个目标。

## 报告状态判断

`passed` 表示强制检查全部通过，且没有未处理的缺陷（只有 `info` 观察项也算通过）；只有未处理的 `medium`/`low` 问题时记为 `passed_with_findings`；强制检查失败、被跳过或有未处理的 `critical`/`high` 问题时记为 `failed`；如果某项检查因缺少目标、依赖或专业知识而跑不起来，优先标记为 `blocked`。网络中断或评估 Agent 自己的工具调用出错，不能直接记成被评估工作流的 `high` finding。

finding 的修复建议要限定好改动边界。例如写“在 config generator 的未知 placeholder 校验中阻断并补上负向 fixture”，就比泛泛写“优化 config”更适合审批和增量实现。

## 聚合后的人工抽查

先重点过一遍 critical/high 项，看有没有启动失败、卡死、破坏文件或虚假成功风险；再排查不同分项是不是指向同一个根因；最后随机抽查几条 passed check 的证据——评估靠不靠谱，不光看它找出了多少问题，还得看它有没有把没真正验证过的项误标成 passed。

如果报告漏掉了肉眼可见的问题，检查评估规则是否覆盖了通用数据流，别把这次碰到的具体字符串硬编码成死规则。改完规则后重跑对应分项，旧 run 留着做对照。
