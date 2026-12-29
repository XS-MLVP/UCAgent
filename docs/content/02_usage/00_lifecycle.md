
# 从启动到验收：任务生命周期

启动新任务前，先选好[应用和工作流](../04_case/applications.md)并准备输入。直接提交和通过 Global 编排都可以选 Single 或 Multi。恢复时沿用任务原来的执行方式。

## 1. 选定工作区和启动入口

| 现在手上有什么 | 操作 | 到哪里看进度 |
| --- | --- | --- |
| 想用自然语言提交任务 | [启动 Global](13_global_agent.md)，说明输入位置、目标和应用 | 在 Agents 树中选中对应的 Single 或 Super |
| 已经选好工作流和 DUT 输入 | 按应用指南直接启动 [Single 或 Multi](../01_start/01_modes_overview.md) | 本地 [TUI](04_tui.md) 或 Console |
| 已有外部 Code Agent | [通过 MCP 连接](../01_start/03_mcp_mode.md)，确认客户端能看到工作流工具 | 客户端对话和对应任务的 Console |
| 在浏览器里管理任务 | [在 Master 中创建或打开任务](../01_start/04_master_mode.md) | Launch、Task 和 Agent 页面 |

记录启动目录、工作区绝对路径、任务目标名（CLI 中的 `dut`）、工作流和配置。续跑时沿用[原任务身份](15_workspaces.md)，不要重新复制输入。

## 2. 看懂当前状态

**single**：在 [TUI](04_tui.md) 左侧看当前阶段，或在 Console 输入 `task_status` 查看阶段列表、`current_tips` 查看当前要求。

**Multi** 在任务详情中查看 Super 的阶段和 Sub 列表。从 Global 进入时，可用 `/agents` 找到编号，再用 `/open task-1` 打开任务。

| 你看到了什么 | 下一步 |
| --- | --- |
| Global 空闲，任务树为空 | 提交明确的任务请求；仅打开界面不会创建任务。 |
| 任务在排队或准备 | 查并发额度和准备日志；准备失败时先核对输入路径和依赖。 |
| Super 在运行，某个 Sub 已显示 Verified | 回到 Super 查看本阶段剩余工作。子任务结果只覆盖分派的部分。 |
| `waiting_human` | 打开 Super，按提示补充输入、审核或处理额度。见[分类处理](11_multi_agent.md#分类处理暂停与恢复)。 |
| 阶段反复失败 | 从第一条 Checker 诊断找出具体文件、用例和所缺证据，再[人工介入](02_assit.md)。 |

## 3. 暂停、继续或结束

在 Web 的 Dashboard、Tasks 或 Agent 页暂停或继续当前执行。人工审核在 Agent 页进行。执行退出后，到 [Launch](07_web_master.md#existing-task) 的 **Resume Task** 核对任务并发起下一次执行。

在终端 Global 主界面操作已启动的任务：

- 暂时停下：输入 `/pause task-1`，等待状态变为 `paused`。
- 原地继续：输入 `/continue task-1`。重开项目后仍需明确要求继续。正式审核和额度追加在 Super 页面处理。
- 输入 `/stop task-1` 结束本次执行，等待进程收尾。任务历史和文件仍然保留。

single 中按 `Ctrl+C` 请求取消当前前台操作，等它结束后再处理，输入 `loop` 继续。在任务根页按 `Ctrl+Q` 回到 Console，任务继续运行。关闭整个实例或从中断恢复，见[运行控制](10_runtime_control.md)。

### 重启已退出的 Super {#super-resume}

在管理根目录下用任务编号定位原工作区。Super 仍存活时，使用 `ucagent continue task-1 --root ./project` 继续。等待进程退出后才能使用 Resume，系统不会自动结束它。

```bash
ucagent resume --root ./project task-1 --preview
ucagent resume --root ./project task-1 --max-subs 3 --model my-model
ucagent resume --root ./project task-1 --from-stage 0 --config ./run.yaml --no-loop
```

每行是一次独立操作。预览只校验并显示设置。提交后返回原任务编号、新执行编号和进程状态，排队或启动中都需要等待。Global 首页用 `/resume task-1 [选项]`，Web 使用 [Resume Task](07_web_master.md#existing-task)。

- 未完成时默认恢复保存的进度。显式选择当前阶段或之前已通过且未跳过的阶段，会重置该阶段及后续进度。完成后必须指定阶段，编号从 0 开始。重跑保留历史和已消耗的预算。
- 默认继承上一次成功初始化并可控制的运行设置。排队取消、初始化失败的参数不会成为下一次默认值。保留原任务目标，`--message` 只补充本次指导。
- 公共、Super 和 Sub 各自继承原执行的 CLI 附加参数（`extra_args`、`extra_new_args`、`extra_resume_args`），包括显式空值。重启 Global 或 Master 后，新的 `UC_ENV_CMD_BACKEND_EX_ARGS`、`_N`、`_C` 环境设置不会替换这些参数。恢复时不能用覆盖项或重载配置来改写它们。
- 需要读文件时，用 `--reload-config` 重读上次选择的文件，或用 `--config FILE` 叠加另一个文件。文件中可调项覆盖继承值，本次显式选项优先。即使与继承值相等，文件中的值也必须符合字段类型，例如 `max_parallel_subs` 必须是整数。默认重启保留各角色原有的对话摘要上限及其继承关系。原工作流、业务配置及其依赖仍须可用并通过一致性校验。
- 可调整 `--backend`、`--model`、`--sub-backend`、`--sub-model`、`--max-subs`（1 到 128）、`--[no-]loop`、`--[no-]log`、`--[no-]exit-on-completion` 和 `--embed-tools {auto,on,off}`。用 `--override multi.super.agent.cmd_timeout=600` 等设置允许调整的超时、重试与模型参数。用 `ucagent resume --help` 查看选项。
- 更改 DUT、工作流、阶段定义、输出路径或权限等受保护项，或传入未知、无效参数，整次请求会报“重启失败”。校验失败保留原执行和预算。

## 4. 确认验收，再决定是否继续

1. **核对任务。** 在 Single 和 Multi 中分别检查已完成、跳过和待处理的阶段。结束执行后，等待 Master 同时显示 `task_outcome=succeeded` 和 `evidence_status=accepted`。
2. **核对产物。** 用任务编号和执行编号打开历史，核对已验收副本。在 Global 中可以用 `AgentStatus` 和 `ReadAgentArtifact` 检查。工作目录里的文件可能已被后续执行修改。
3. **选择下一步。** 对已验收的任务，Global 的 `StartWorkflowTask` 会复用原结果（`reused_result`）。Single 在最后一个有效阶段通过 `Complete` 后完成阶段验证。若提示等待收尾，在任务终端输入 `stop` 提交验收。恢复已完成的进度后，`loop` 不会重做任务。只查结论时直接读报告；有新增需求时请提交新任务；要把已验收文件交给另一个工作流，请使用[工作流接力](12_workflow_handoff.md)。

多个独立任务可[并发](../04_case/01_multirun.md)或[批量](../04_case/02_batchrun.md)执行。未通过验收时按[运行排障](14_troubleshooting.md)查同一次执行的日志。
