
# TUI

## TUI（界面与操作）

UCAgent 自带基于 Textual 构建的终端界面（TUI），用于在本地交互式观察任务进度、消息流与控制台输出，并直接输入命令（如启动循环、查询状态、执行工具和服务控制命令等）。

启动已有工作区时传入 `--tui`，或从普通 Console 输入 `tui`。下文以 single 的执行界面为例。multi 的 Global 首页提供自然语言对话和 Agent 树；Super/Sub 页面导航和本机连接方式见 [Global Agent](13_global_agent.md)。

### 界面组成

- Mission 面板（左侧）

  - 阶段列表：显示当前任务的阶段（索引、标题、阶段技能（技能开启时）、失败数、耗时）。颜色含义：
    - 绿色：位于当前索引之前的非跳过阶段；实际完成状态看 `task_status`
    - 红色：当前进行阶段
    - 黄色：被跳过的阶段（显示“skipped”）
  - Changed Files：输出目录中近期修改的文件。较新的文件以绿色显示。
  - Tools Call：工具调用状态与计数。忙碌中的工具会以黄色高亮（如 SqThink(2)）。
  - Daemon Commands：当前会话的后台操作（带开始时间和已运行时长）。
  - Status：模型、运行时间和上下文等 Agent 统计。

- Message 面板（右侧）

  - 实时消息流（例如模型回复、后端公开的推理摘要、工具调用和系统提示）。命令行后端公开的思考文本以 `[Thinking]` 开头。
  - 支持焦点与滚动控制。标题固定为 `Message`，历史淘汰时不改变标题；队列溢出和长行截断仍保留正文中的省略提示。

- Console（底部）
  - Output：命令与系统输出区域，支持分页浏览；历史淘汰时标题仍为 `Console`。
  - Input：命令输入行（默认提示符 `(UnityChip)`）。提供历史、补全，前台操作执行时显示转圈提示与活动命令。
  - Console 下方的状态栏显示运行时间、模型、后端、速率与空闲时间等摘要。

普通 TUI 的阶段时间每秒刷新；Super/Sub 页面在等待下一次远端状态时，也会根据最近快照推进活动阶段时间，断开连接后停止估算。已结束阶段的耗时保持固定。阶段列表刷新不读取产物历史详情。

消息按 0.1 秒周期分批显示，每次最多处理 8,192 字符、128 个换行；积压内容在后续刷新中继续处理。Message 保留最多 1,000 条已完成行、65,536 字符；单行（包括尚未换行的内容）最多保留末尾 4,096 字符。Console 的回放最多保留 1,000 个片段、65,536 字符，渲染区最多保留 1,000 行；单次直接写入最多显示末尾 8,192 字符、128 行。待显示队列最多保留 262,144 字符和 4,000 个片段，超过上限保留近期内容并标明省略。

CLI 任务输入使用与 LangChain 一致的简洁展示文本，完整任务上下文仍发送给模型。用户输入或文件正文中的 JSON 保持原文显示。

这些上限只作用于显示和回放，不截断模型上下文、Check/Complete 的证据或原始操作结果。大量输出时，消息可能分批出现，早期内容不能无限向上滚动。超过 64 KiB 的操作结果自动通知只显示查询入口，可用 `GET /api/operations/{operation_id}` 读取完整结果。普通显示文本是否有完整磁盘副本取决于运行时日志归档；界面本身不承诺保存全部输出。测试日志的保存位置见[运行排障](14_troubleshooting.md#卡顿与内存占用)。

### 操作与快捷键

**全局操作**

- Enter：执行注册命令。`quit/exit/q` 或 Ctrl+Q 仅退出 TUI，任务和服务继续运行；`shutdown` 关闭整个实例。
- Ctrl+C：请求取消本会话的前景操作；空闲时不退出界面。
- Esc：
  - 若帮助面板已打开，关闭帮助面板；
  - Message 面板获焦时，退出手动滚动并返回末尾；
  - 单任务的输入行获焦时，即使正在分页也会清空当前输入。
- Tab：聚焦输入行，或在输入行中补全命令；连续按 Tab 可浏览候选项。Shift+Tab 切到上一个可聚焦控件。
- 输入行获焦时，Shift+Left / Shift+Right 选择文本。输出区获焦时，Shift+Right 清除当前显示，不删除日志文件。

**面板大小调整**

- Ctrl+Left / Ctrl+Right：缩小/增大左侧 Mission 面板宽度。
- Ctrl+Up / Ctrl+Down：增大/缩小底部 Console 输出区域高度。
- Ctrl+H / Ctrl+J / Ctrl+K / Ctrl+L：Vim 风格的面板调整快捷键，功能分别等同于 Ctrl+Left / Ctrl+Down / Ctrl+Up / Ctrl+Right（即 h=左 j=下 k=上 l=右）。

**Console 操作**

- Up / Down：
  - 若 Output 在分页模式，用于滚动输出；
  - 否则用于命令历史导航（将历史命令放入输入行，可编辑后回车执行）。
- PageUp / PageDown：在 Console Output 中翻页浏览。

分页时，按 PageDown 翻到末尾可恢复跟随最新输出并保留输入草稿。Super/Sub 页面的 Esc 行为见 [Global Agent](13_global_agent.md)。

**Messages 面板操作**

- Up / Down（Messages 面板获焦时）：手动滚动消息列表。
- Esc（Messages 面板获焦时）：退出手动滚动，恢复自动跟随最新消息。

**主题与帮助**

- Ctrl+T：打开主题选择器弹窗。选中主题后按 Enter 确认，按 Esc 取消并恢复原主题。
- F1：显示/隐藏快捷键帮助面板。

退出 TUI 后，可在同一个 Console 输入 `tui` 重新打开界面。普通 Console 中的 `q`、`quit`、`exit` 会关闭实例。TUI 中空回车不会重复上一条命令。

### 命令与用法

- 普通命令：直接输入并回车，例如 `loop`、`task_status`、`current_tips` 和 `help`。
- 历史命令：用 Up / Down 选择历史命令，再按 Enter 执行。
- 清屏：输入 `clear` 并回车，仅清空 Console Output（保留 Message 面板内容和日志文件）。
- 后台命令：命令末尾添加 `&` 标记本会话的后台操作，完成后在 Output 提示；不会增加模型并发名额，Ctrl+C 只针对活动前台操作。
- 系统命令必须显式使用 `shell <command>`；未知命令直接报错，不提供 Python 表达式执行。
- 活动操作显示在命令输入框上方；`list_demo_cmds` 展示配置中的示例命令。

命令 JSON 参数、服务启停、操作查询与实例关闭的完整说明见[运行控制](10_runtime_control.md)。

#### 消息配置（messages_config）

LangChain 后端用 `messages_config` 查看配置，用 `messages_config <key> <value>` 调整当前实例的消息压缩设置。token 数与消息数独立判断，任一超过启用的阈值时触发压缩。

- `max_tokens`：预估上下文 token 上限，`0` 禁用该条件。
- `max_keep_msgs`：上下文消息数上限，`0` 禁用该条件。
- `max_summary_tokens`：每次摘要的输出 token 上限，必须大于 `0`。
- `tail_keep_msgs`：每次压缩后原样保留的最近消息数。启用 `max_keep_msgs` 时，保留数不得超过该值。

```text
messages_config
messages_config max_keep_msgs 200
messages_config max_tokens 131072
```

`status` 只用三个紧凑字段显示消息压缩状态：`ProviderTokens` 按 `input/output/total` 显示服务端累计 token，`Context` 按 `当前值/阈值` 显示预估 token 和消息数，`Compression` 显示最近一次压缩的原因和前后规模。服务端未返回 usage 时，`ProviderTokens` 显示 `unavailable`；详细配置使用 `messages_config` 查看。

Messages 和 Console Output 默认跟随最新内容。手动浏览后滚动到末尾可恢复跟随。按 Esc 时先确认焦点所在：输入行获焦时会清空草稿。

## 与 Web Master 协同使用

TUI 与 Web 并非互斥，推荐按场景组合：

1. TUI 适合本地快速调试与细粒度命令输入。
2. Web Master 适合集群化观察、托管任务运维与远程协作。

协同建议：

1. 用 Launch 页面准备输入，按选定工作流启动任务。
2. 用 Task 页面跟踪启动与日志。
3. 进入 Agent 页面执行阶段批量控制与结果复盘。
4. 若该任务已有本地 Console/TUI，可在那里继续操作。`--web-terminal` 可与本地终端并用；用任务自己的 URL 区分浏览器会话。

托管任务的操作入口见 [Web Master 使用指南](07_web_master.md)。
