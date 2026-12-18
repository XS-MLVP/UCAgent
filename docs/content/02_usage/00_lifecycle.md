
# 从启动到验收：任务生命周期

启动新任务前，先选好[应用和工作流](../04_case/applications.md)并按要求准备输入。继续已有任务时，先找到原工作区，确认当时用的是单任务（single）还是多 Agent（multi）模式——两种模式查看进度和恢复任务的方式不同。

## 1. 选定工作区和启动入口

| 现在手上有什么 | 操作 | 到哪里看进度 |
| --- | --- | --- |
| 想用自然语言提交任务 | [启动 Global](13_global_agent.md)，说明输入位置、目标和应用 | 在 Agents 树中选中负责这项任务的 Super |
| 已经选好工作流和工作区 | 用[单任务模式](../01_start/01_modes_overview.md#普通模式)，按应用指南直接启动 | 本地 [TUI](04_tui.md) 或 Console |
| 已有外部 Code Agent | [通过 MCP 连接](../01_start/03_mcp_mode.md)，确认客户端能看到工作流工具 | 客户端对话和对应任务的 Console |
| 在浏览器里管理项目 | [在 Master 中创建或打开项目](../01_start/04_master_mode.md) | Projects、Task 和 Agent 页面 |

记录启动目录、工作区绝对路径、任务目标名（CLI 中的 `dut`）、工作流和配置。续跑时沿用[原项目身份](15_workspaces.md)，不要重新复制输入。

## 2. 看懂当前状态

**single**：在 [TUI](04_tui.md) 左侧看当前阶段，或在 Console 输入 `task_status` 查看阶段列表、`current_tips` 查看当前要求。

**multi**：在 Global 中输入 `/agents`，用 `/open task-000001` 打开具体任务（替换为实际编号）。Super 负责整个工作流，Sub 负责分配给它的部分。

| 你看到了什么 | 下一步 |
| --- | --- |
| Global 空闲，任务树为空 | 提交明确的任务请求；仅打开界面不会创建任务。 |
| 任务在排队或准备 | 查并发额度和准备日志；准备失败时先核对输入路径和依赖。 |
| Super 在运行，某个 Sub 已显示 Verified | 回到 Super 查看本阶段剩余工作。子任务结果只覆盖分派的部分。 |
| `waiting_human` | 打开 Super，按提示补充输入、审核或处理额度。见[分类处理](11_multi_agent.md#分类处理暂停与恢复)。 |
| 阶段反复失败 | 从第一条 Checker 诊断找出具体文件、用例和所缺证据，再[人工介入](02_assit.md)。 |

## 3. 暂停、继续或结束

在 Global 主界面操作已启动的任务：

- 暂时停下：输入 `/pause task-000001`，等待状态变为 `paused`。
- 原地继续：输入 `/continue task-000001`。重开项目后仍需明确要求继续。正式审核和额度追加在 Super 页面处理。
- 结束本次执行：输入 `/cancel task-000001`，等待进程收尾。任务历史和文件仍然保留。

single 中按 `Ctrl+C` 请求取消当前前台操作，等它结束后再处理，输入 `loop` 继续。`Ctrl+Q` 只从 TUI 返回 Console。关闭整个实例或从中断恢复，见[运行控制](10_runtime_control.md)。

## 4. 确认验收，再决定是否继续

1. **核对任务。** single 查看已完成、跳过和待处理的阶段。multi 等待 Master 的 `task_outcome=succeeded` 且 `evidence_status=accepted`。注意：控制请求返回成功、进程退出或 Super 显示执行完成，都还不算最终验收。
2. **核对产物。** single 查看原工作区的输出目录。multi 在 Global 请 Agent 用 `AgentStatus` 确认任务，再用 `ReadAgentArtifact` 读取已验收的快照。对照工作流要求确认文件属于本次执行，并核对仍需人工判断的内容。
3. **选择下一步。** 对已验收的任务，Global 的 `/continue` 会复用原结果（`reused_result`）。single 在 `Exit` 后向同一进程发送 `loop` 不会重做任务，但重新启动后 `loop` 仍可能调用模型。只查结论时直接读报告；有新增需求时请提交新任务；要把已验收文件交给另一个工作流，请使用[工作流接力](12_workflow_handoff.md)。

多个独立任务可[并发](../04_case/01_multirun.md)或[批量](../04_case/02_batchrun.md)执行。未通过验收时按[运行排障](14_troubleshooting.md)查同一次执行的日志。
