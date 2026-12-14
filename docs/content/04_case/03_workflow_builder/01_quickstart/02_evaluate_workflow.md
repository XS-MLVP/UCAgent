
# 启动评估工作流

评估流程用于独立审查已经生成的业务工作流。静态评估读取 `workflow/`，可运行白名单中的确定性检查。需要启动完整子工作流时，显式选择运行评估。

## 评估前提

首次评估前，确认已完成 [Builder 环境配置](00_overview.md#环境配置)和[生成工作流的本机配置](01_build_workflow.md#6-构建结束后的检查)。前者保存在 `.workflow_builder/local.mk`，后者在生成工程的 `.workflow/local/environment.yaml`。在新终端中先设置本机路径，已导出时沿用已有值：

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
make configure-check
make -C "$HOME/work/ucagent_tasks/docx/workspace/workflow" configure-check
```

先确保 Builder 检查通过。生成工程配置失败时保留日志和退出码，作为环境评估依据。静态评估只运行白名单内的检查目标；运行评估按模式启动生成工程的 `run_tui` 或 `run_inc_tui`。

评估入口会初始化工作区中的 `eval/`、`res/` 和 `tmp/`，专业知识由用户补充到 `res/`。评估目标会重新创建构建工作区的 `.ucagent/`，因此应先结束同一工作区中的构建或增量运行，并备份仍需保留的运行状态或日志。

## 分项运行

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_tools
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_checkers
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_flow
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_env
```

四项职责分别是：

- `eval_tools`：存在性、UCAgent 注册语法、可调用性、错误结构和业务需求覆盖。
- `eval_checkers`：源码、`do_check` 的 docstring、构造参数、注册一致性、真实生产链与正反测试夹具。
- `eval_flow`：`config.yaml`、`config/inc.yaml` 等流程配置、阶段衔接、引用与输出文件、指导文档和用户文档。
- `eval_env`：生成工作流的 Makefile、`setup.py`、shell、依赖、路径、端口和迁移能力。

也可以顺序运行并聚合：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval
```

## 运行评估

只有静态检查无法回答“实际流程是否卡住或产物是否可用”时，才选择：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_runtime_default
```

增量运行模式使用 `run_eval_runtime_inc`。两者分别以 `default` 或 `inc` 模式运行生成工作流中的 `input/example/`，写入同一个 `eval/run_report.json`。运行评估会在生成工作流中实际执行目标，产生运行状态和业务输出；它与修复生成工作流本身的 `run_inc` 是不同的入口。

## 读取结果

报告位于构建工作区的 `eval/`，聚合命令为：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" aggregate_eval
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
```

一个有效 finding 应包含稳定 ID、严重程度、对象、证据、影响和建议，并保存在对应评估 run 中。导致 UCAgent 无法启动、流程卡死、错误部署或破坏正式文件的问题优先级最高；需求未满足却被报告为成功同样属于高风险。

![评估工作流运行界面](../resource/evaluation_workflow_running.png)

## 失败判断

评估 Agent 自己连续失败不等于被评估工作流存在问题。应先区分：报告写入工具参数错误、参考文件过多引发上下文问题、网络流中断、评估指导冲突，还是确实找到了目标缺陷。只有带源码或确定性命令证据的结论才能进入审批。

## 各分项的最小证据

| 分项 | 至少应提供的证据 |
| --- | --- |
| tools | spec、源码入口、注册记录、一次正常调用和一次失败调用 |
| checkers | spec、类和 `do_check` 的 docstring、构造参数、阶段绑定、真实生产者产物和可达反例 |
| flow | 变量定义与使用、阶段输入输出映射、具体 reference 文件、GuideDoc |
| env | Make 变量传递、setup check、依赖声明、路径和端口检查 |

评估不能因为源文件很长就只搜索类名，也不能为了“完整”一次全文读取所有组件。每次处理一个目标，先读索引和直接依赖，把证据写入报告后再进入下一个目标。

## 报告状态判断

`passed` 表示强制检查均通过，且没有未处理的缺陷；只有 `info` 观察也可以通过。仅有未处理的 `medium`/`low` 问题时为 `passed_with_findings`。强制检查失败、被跳过或有未处理的 `critical`/`high` 问题时为 `failed`；有检查因缺少目标、依赖或专业知识而无法执行时优先标记 `blocked`。网络中断或评估 Agent 调用错误不能直接算作被评估工作流的 `high` finding。

一个 finding 的 recommendation 应限定修复范围。例如指出“在 config generator 的未知 placeholder 验证中阻断并增加负向 fixture”，比“优化 config”更适合审批和增量实现。

## 聚合后的人工抽查

先按 critical/high 查看是否有启动、卡死、破坏文件或虚假成功风险；再检查不同分项是否重复同一根因；最后随机抽查 passed check 的证据。评估质量不仅看找到了什么，也看它是否错误地把没有验证的项目写成 passed。

如果报告遗漏肉眼明显的问题，应检查评估规则是否覆盖通用数据流，而不是把此次具体字符串硬编码为唯一规则。修正规则后重新运行对应分项，保留旧 run 供比较。
