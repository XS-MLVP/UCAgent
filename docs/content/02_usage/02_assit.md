
# 人工介入与阶段审核

任务卡住时，可以暂停执行、补充资料或修复环境，再让 Agent 继续。需要由人决定能否进入下一阶段时，提前设置[人工审核](#4-强制人工审核)。

下面的命令用于 **single 的 Console 或 TUI**。从 Global 提交的任务，在对应的 Super 中[处理暂停和审核](11_multi_agent.md#分类处理暂停与恢复)。

## 1. 什么时候介入

适合人工介入的情况包括：

- 需求有歧义，或交付范围需要负责人确认；
- 缺少输入文件、依赖或工具配置；
- Checker 失败信息已经明确，但模型没有修好；
- 检查进程超时，需要查看日志并终止后重试。

## 2. 暂停和查看状态

在本地 Console/TUI 按 `Ctrl+C`，可取消当前会话正在运行的前台操作（不会关闭界面或实例）。由 UCAgent 命令行 backend 启动的外部 Code Agent 同样通过 `Ctrl+C` 取消；手动双终端启动的客户端则使用客户端自身的暂停方式。

请等待当前操作彻底结束后再修改阶段状态或调用其他工具，详细规则见[运行控制](10_runtime_control.md)。运行期间可随时执行以下只读查询：

```text
task_status
status
current_tips
task_detail 2
changed_files
```

`task_status` 显示当前阶段索引和阶段列表，`status` 显示 Agent 运行统计，`current_tips` 显示当前阶段任务和 Checker 要求。`task_detail 2` 查看指定阶段详情，`changed_files` 列出输出目录中最近修改的文件。

## 3. 检查、修复和继续

1. 确认前一个操作已结束。若 `Check` 返回 `failure_summary`，先读 `error_code`、`error` 和 `next_action`，再结合可用的 `artifact`、`location` 和 `expected` 定位问题。没有摘要时查看原始结果；也可用 `tool_invoke Check {"stage_args":{"full_output":true}}` 重新检查并获取完整结果。
2. 按提示补齐文件或修复环境。若改动会影响已生成的内容，先重新生成或运行相关步骤。
3. 重新检查：

```text
tool_invoke Check
```

4. 若 `progress_summary.status` 为 `batch_advanced`，说明本批已通过。按 `progress_summary.progress` 中的 `diagnostic` 处理下一批。直到 `check_pass: true` 后，才记录本阶段实际完成的工作并提交验收。把示例中的日志替换为本次操作和检查结果：

```text
tool_invoke SetCurrentStageJournal {"journal":"<本次修改、检查结果和未决问题>","mode":"append"}
tool_invoke Complete
```

`Complete` 要求当前阶段已有日志，并重新执行该阶段的验收。遇到拦截提示时按对应方式处理后再重试 `Complete`：

- **参考文件未读**：对 `observed.unread_files` 中的每个工作区相对路径，分别执行一次 `tool_invoke ReadTextFile {"path":"<reported-path>"}`。
- **缺少技能证据**：让 Agent 继续执行并按[技能使用流程](08_skill.md#使用流程与证据)补齐。
- **需要人工审核**：按下节说明确认后再次提交。

5. 等待前述工具调用完成，再选择一种方式继续 Agent 循环：

```text
loop
loop 请根据最新补充的要求继续
```

如果 `Check` 长时间没有输出，先看运行日志和操作状态。本会话的活动前台检查可按 `Ctrl+C` 请求取消；也可通过 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)按 ID 查询和取消。检查诊断工具的调用格式为：

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

`StdCheck` 用于读取 Checker 的输出，`KillCheck` 只负责终止正在运行的检查进程。它们与 `loop`、`tool_invoke Check` 共用同一个前台执行通道，无法在通道被占用时直接打断当前任务；如果返回 `busy`，请先用上面的取消方式停掉原操作，等它结束后再重新执行 `Check`。

## 4. 强制人工审核 {#4-强制人工审核}

可以让某个阶段在 Checker 通过后等待人工确认。下列命令按需选用：前三行分别为指定阶段开启审核、为所有适用阶段开启审核、关闭指定阶段的审核。最后两行查询当前状态和审核列表。

```text
hmcheck_set 2 true
hmcheck_set all true
hmcheck_set 2 false
hmcheck_cstat
hmcheck_list
```

以上索引以 `task_status` 显示的阶段序号为准；`hmcheck_list` 只列出开启了人工审核的阶段，`hmcheck_set all true` 会覆盖当前及后续未完成、未跳过的阶段。模型运行期间修改审核或阶段开关可能返回 `busy`，需先暂停并等待操作结束；如果 Web 或 API 提示状态版本过期，刷新页面核对最新状态后再提交。

**建议等 `Complete` 请求人工审核后再批准。** 批准记录绑定在阶段上，而不是具体某版文件；如果提前批准，即使后续产物又有改动，下一次 `Complete` 也可能直接沿用这次决定。若误批且当前阶段尚未完成，先暂停并等待操作结束，执行 `hmcheck_fail 产物已变更，请重新审核` 撤回，再用 `hmcheck_cstat` 核对。

查看当前阶段的文件和检查结果，选择通过或拒绝。下面以审核测试计划为例：

```text
hmcheck_pass 已检查规格和测试覆盖
hmcheck_fail 需要补充边界用例
```

以上两条命令二选一。拒绝后，输入 `loop 请补充边界用例并重新检查` 让 Agent 修改并复验。`loop` 继续运行但不会批准阶段；用 `hmcheck_cstat` 确认拒绝仍有效，通过 `hmcheck_pass` 批准后再调用 `Complete`。也可用以下命令一步批准并续跑：

```text
hmcheck_pass_and_continue 已确认
```

HM 用于控制人工审核；Web 页面上的 LFail/LPass 对应 [LLM 失败建议和通过评审](06_llm_check.md)，不能替代人工确认。

## 5. 权限和阶段控制

查看或调整 Agent 工具的可写路径。以下假设 `scratch/` 和 `inputs/` 已存在，并且待增加的规则尚未在列表中：

```text
list_rw_paths
add_write_path scratch
add_un_write_path inputs
del_write_path scratch
del_un_write_path inputs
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
| `loop [说明]` | 启动或继续模型循环 | `loop 复查边界条件` |
| `pause` | 请求在安全边界暂停 | `pause` |
| `help` | 查看当前版本命令 | `help` |
| `q` | 离开当前任务界面 | `q` |
| `shutdown` | 明确关闭整个实例 | `shutdown` |

Console 和 TUI 中的 `q`、`exit`、`quit` 都离开当前视图，TUI 也可按 `Ctrl+Q`。用 `shutdown` 结束实例。详见[运行控制](10_runtime_control.md)。

`tool_invoke` 的参数格式是：

```text
tool_invoke <tool_name> {"key": "value"}
```

参数使用 JSON 对象，布尔值使用 `true/false`。

### ToffeeUT 示例：处理批次诊断并复跑用例

在 `toffee-ut:ut` 中，`UT_BATCH_PENDING` 的 `observed.items` 最多列出 12 个缺项，`observed.remaining` 是当前批次缺项总数。遇到 `UT_SOURCE_REVIEW_PENDING`，核对 `observed.changed_sources` 和 `observed.invalid_entries`，按 `next_action` 重新审阅并调用 `Check`。

`RunToffee.targets` 可指定已登记测试的工程相对路径或实际 pytest node ID（参数化用例包含 `[参数ID]`）。把下面的示例换成本工程的节点：

```text
tool_invoke RunToffee {"targets":["testbenches/adder/tests/test_adder.py::test_add"],"timeout":120}
```

## 7. Master 页面

Master 的 Dashboard、Task 和 Agent 页面可以查看日志、阶段文件和 Diff，并批量设置 HM、Skip、LFail、LPass。页面操作和本地命令作用相近，但入口和权限由 Master 配置决定；详细说明见 [Web Master 使用指南](./07_web_master.md)。

需要浏览器终端与本地终端同时可用时，使用 `--web-terminal`；与 `--web-console` 的区别见[参数说明](./03_option.md#界面与显示)。

## 8. 恢复原则 {#8-恢复原则}

恢复前保留 `.ucagent/`、输入文件和工作流产物，确认旧实例与外部客户端均已停止，并沿用原工作区、目标名、工作流、配置、`--backend` 和 `--output`。

如果想先核对进度再继续，请在启动命令中加上 `--tui` 或 `--human`，去掉 `--loop` 和 `--no-history`，同时确认配置里没有自动运行的启动命令（无界面、无服务的 single 模式会在启动后直接发起模型执行）。

进入 TUI 或 Console 后，先用 `task_status` 与 `current_tips` 核对恢复的阶段和剩余工作，确认无误再输入 `loop` 或让外部客户端继续。
