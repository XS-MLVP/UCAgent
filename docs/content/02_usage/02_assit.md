
# 人机协同验证

UCAgent 允许在阶段执行、测试或 Checker 失败时暂停，人工修复文件或环境，再让 Agent 继续。普通模式和 MCP 模式使用同一套 Console 命令；Master 模式把常用操作放到 Web 页面。

## 1. 什么时候介入

适合人工介入的情况包括：

- 规格、功能点或测试计划需要人工确认；
- 测试环境、依赖或仿真器配置需要修改；
- Checker 失败信息已经明确，但模型没有修好；
- 检查进程超时，需要查看日志并终止后重试。

测试失败本身不等于 DUT 缺陷。先确认 fixture、参考模型、API、复位/时序和断言没有问题，再决定是否记录 Bug。

## 2. 暂停和查看状态

在本地 Console/TUI 按 `Ctrl+C`，请求取消当前交互会话最近的活动前台操作；这不关闭界面或实例。若外部 Code Agent 由 UCAgent 的命令行 backend 启动，也通过该操作取消；手动双终端启动的客户端则使用自己的暂停方式。等待活动操作结束后再修改阶段状态或重新调用工具，详细规则见[运行控制](10_runtime_control.md)。运行中可随时查询：

```text
task_status
status
current_tips
task_detail 2
changed_files
```

`task_status` 显示当前阶段索引和阶段列表，`status` 显示 Agent 运行统计，`current_tips` 显示当前阶段任务和 Checker 要求。`task_detail 2` 查看指定阶段详情，`changed_files` 列出输出目录中最近修改的文件。

## 3. 检查、修复和继续

1. 确认前一个模型或工具操作已结束。若 `Check` 返回 `failure_summary`，先读 `error_code`、`error` 和 `next_action`，再结合可用的 `artifact`、`location` 和 `expected` 定位问题。`UT_BATCH_PENDING` 的 `observed.items` 最多列出 12 个缺项，`observed.remaining` 是当前批次缺项总数；按当前批次和提示中的指南补齐证据。没有摘要时查看原始结果；也可用 `tool_invoke Check {"stage_args":{"full_output":true}}` 重新检查并获取完整结果。
2. 手动编辑文件或修复环境，必要时用本页的 `RunToffee` 示例复跑单个用例。
3. 重新检查：

```text
tool_invoke Check
```

4. 若 `progress_summary.status` 为 `batch_advanced`，说明本批已通过。查看 `progress_summary.progress` 的 `success` 和下一批 `diagnostic`。`UT_BATCH_PENDING` 按上述缺项处理；`UT_SOURCE_REVIEW_PENDING` 则核对 `observed.changed_sources` 和 `observed.invalid_entries`，按 `next_action` 重新审阅并调用 `Check`。直到 `check_pass: true` 后，才记录本阶段工作并尝试完成：

```text
tool_invoke SetCurrentStageJournal {"journal":"已修复 fixture，相关测试和 Check 均通过","mode":"append"}
tool_invoke Complete
```

`Complete` 要求当前阶段已有日志，并重新执行该阶段的验收。如果提示参考文件未读，对 `observed.unread_files` 中的每个工作区相对路径各输入一次 `tool_invoke ReadTextFile {"path":"<reported-path>"}`，再调用 `Complete`。如果要求技能证据，让 Agent 继续执行并按[技能使用流程](08_skill.md#使用流程与证据)补齐。需要人工审核时，按下节确认后再次调用 `Complete`。

5. 等待前述工具调用完成，再选择一种方式继续 Agent 循环：

```text
loop
loop 已修复 fixture，请重新运行失败用例并完成当前阶段
```

如果 `Check` 长时间没有输出，先看运行日志和操作状态。本会话的活动前台检查可按 `Ctrl+C` 请求取消；也可通过 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)按 ID 查询和取消。检查诊断工具的调用格式为：

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

`StdCheck` 读取 Checker 可提供的输出；`KillCheck` 只终止正在运行的检查进程。它们与 `loop`、`tool_invoke Check` 共用模型操作槽位，不能用来打断正在占用该槽位的操作。遇到 `busy` 时用上述取消入口，等待原操作结束后再重新 `Check`。

## 4. 强制人工审核 {#4-强制人工审核}

可以让某个阶段在 Checker 通过后等待人工确认：

```text
hmcheck_set 2 true
hmcheck_set all true
hmcheck_set 2 false
hmcheck_cstat
hmcheck_list
```

以 `task_status` 显示的展平索引为准；`hmcheck_list` 只列出设有人工审核的阶段。`hmcheck_set all true` 针对当前及后续未完成、未跳过的阶段。审核和阶段开关修改可能因模型运行中返回 `busy`，应先暂停并等待；Web/API 操作若提示状态版本过期，刷新后重新确认再提交。

等 `Complete` 报告需要人工审核后，查看当前阶段的产物和测试结果，选择通过或拒绝：

```text
hmcheck_pass 已检查规格和测试覆盖
hmcheck_fail 需要补充边界用例
```

以上两条命令二选一。拒绝后，输入 `loop 请补充边界用例并重新检查` 让 Agent 修改并复验。`loop` 继续运行但不会批准阶段；用 `hmcheck_cstat` 确认拒绝仍有效，通过 `hmcheck_pass` 批准后再调用 `Complete`。也可用以下命令一步批准并续跑：

```text
hmcheck_pass_and_continue 已确认
```

HM 是人工审核开关。Web 页面的 LFail/LPass 控制 [LLM 失败建议和通过评审](06_llm_check.md)，不能代替人工确认。

## 5. 权限和阶段控制

查看或调整 Agent 工具的可写路径。以下假设 `scratch/` 和 `Adder/` 已存在，并且待增加的规则尚未在列表中：

```text
list_rw_paths
add_write_path scratch
add_un_write_path Adder
del_write_path scratch
del_un_write_path Adder
```

删除规则时，使用 `list_rw_paths` 返回的条目原文。上述命令更新工具写入规则；运行时修改文件系统权限用 `protect_files_on` / `protect_files_off`。

工作流阶段控制（将示例索引换为当前任务的实际索引）：

```text
skip_stage 3
unskip_stage 3
tool_invoke GoToStage {"index":2}
```

`skip_stage` 与 `unskip_stage` 只修改尚未运行的后续阶段。`GoToStage` 可切换到已到达且未跳过的阶段，但不会自动重验旧产物。启动时的 `--skip`、`--unskip` 和 `--force-stage-index` 见[参数说明](./03_option.md)。

## 6. 常用命令表

| 命令 | 作用 | 示例 |
| --- | --- | --- |
| `task_status` | 查看阶段进度与索引 | `task_status` |
| `status` | 查看 Agent 运行统计 | `status` |
| `task_detail` | 查看阶段详情 | `task_detail 2` |
| `current_tips` | 获取当前阶段指导 | `current_tips` |
| `tool_list` | 列出可用工具 | `tool_list` |
| `tool_invoke` | 在 Console 中调用工具 | `tool_invoke Check` |
| `hmcheck_set` | 设置人工审核 | `hmcheck_set 2 true` |
| `hmcheck_pass` / `hmcheck_fail` | 通过或拒绝人工审核 | `hmcheck_pass 已确认` |
| `skip_stage` / `unskip_stage` | 跳过或恢复阶段 | `skip_stage 3` |
| `loop` | 继续模型循环 | `loop` |
| `help` | 查看当前版本命令 | `help` |
| `quit` | 普通 Console 关闭实例；TUI 仅退出界面 | `quit` |
| `shutdown` | 明确关闭整个实例 | `shutdown` |

普通 Console 中的 `q/exit/quit` 关闭整个实例；TUI 中的这些命令及 Ctrl+Q 仅退出界面，任务和服务继续运行。`shutdown` 在两种界面中都明确关闭整个实例。

`tool_invoke` 的参数格式是：

```text
tool_invoke <tool_name> {"key": "value"}
```

参数使用 JSON 对象，布尔值使用 `true/false`。在 `toffee-ut:ut` 中，`RunToffee.targets` 可指定已登记测试的工程相对路径或实际 pytest node ID（参数化用例包含 `[参数ID]`）。把下面的示例换成本工程的节点：

```text
tool_invoke RunToffee {"targets":["testbenches/adder/tests/test_adder.py::test_add"],"timeout":120}
```

## 7. Master 页面

Master 的 Dashboard、Task 和 Agent 页面可以查看日志、阶段文件和 Diff，并批量设置 HM、Skip、LFail、LPass。页面操作和本地命令作用相近，但入口和权限由 Master 配置决定；详细说明见 [Web Master 使用指南](./07_web_master.md)。

需要浏览器终端与本地终端同时可用时，使用 `--web-terminal`；与 `--web-console` 的区别见[参数说明](./03_option.md#界面与显示)。

## 8. 恢复原则 {#8-恢复原则}

UCAgent 会在工作区保存阶段历史。确认旧的 UCAgent 和 Code Agent 已停止后，用相同的工作区、DUT、工作流、配置和输出目录重新启动。若上次指定了 `--output`，请再次传入原值，以便找到同一工程的产物。先执行 `task_status` 与 `current_tips`，确认恢复到的阶段和剩余工作，再输入 `loop` 或让外部 Agent 继续。恢复时保留 `.ucagent/`、测试报告和工作流产物。
