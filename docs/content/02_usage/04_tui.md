
# TUI 终端界面

在终端界面（TUI）里可以查看任务进度、阅读模型和工具的消息、输入命令。启动时加 `--ui tui`，或在普通 Console 输入 `tui`。

## 确认自己在哪个界面

- **看到 Agents 树**：你在 Global 编排界面。通过 [Global](13_global_agent.md) 对话，选中已有任务查看进度。
- **看到 Mission 和 Console** 时，你正在查看执行详情。直接启动或接入 Single、Super 时，任务本身就是根页。

| 入口 | 从当前页面逐级返回 |
|---|---|
| Global 树直接选 Sub，或经 Super 进入 | Sub → 所属 Super → Global → Global Console |
| 直接在 Super 选 Sub，或 `ucagent attach TASK --sub ID` | Sub → 所属 Super → Super Console |
| Global 选择 Single | Single → Global → Global Console |
| 直接启动或接入 Single | Single → Single Console |

同一 Sub 的标题、布局、帮助和输入方式与入口无关。补充指导经所属 Super 发送，并绑定当前尝试。历史尝试只读。

用 `ucagent attach --path workspace/task-1@Adder@toffee-ut@ut` 接入已有的 Single 或 Super 执行，也可以用 `ucagent attach task-1 --root workspace`。用 `ucagent attach --path workspace` 进入 Global。终端会话各自保留工作目录、草稿、前台操作和滚动位置。断开窗口不会结束任务。用 `--execution CLIENT_ID` 指定历史执行，详情见 [Global Agent](13_global_agent.md)。

查看某次 Sub 尝试时，在管理根执行 `ucagent attach task-1 --root workspace --sub stage-001-prepare-sub-001 --execution CLIENT_ID --attempt 2`。请替换任务、Sub 和执行标识。`--attempt` 从 1 开始，必须同时指定 `--sub` 和 `--execution`。指定的历史不存在时显示错误，不会切换到最近一次尝试。

## 界面组成

左侧 **Mission** 显示当前阶段，右侧 **Message** 显示模型和工具的消息，下方 **Console** 接收命令并显示输出。下图是在 OpenCode 后端启动自动验证前，手动检查 Adder 输入的界面。

![单任务 TUI：Mission 显示当前输入盘点阶段，Console 显示 Adder 的 RTL 和规格路径](../01_start/single-adder.png)

要复现上图，先[准备 DUT 输入](../01_start/02_normal_mode.md#21-准备-dut)，再从项目目录新建任务。

```bash
ucagent run Adder --app toffee-ut --single --backend opencode --ui tui
```

输入 `tool_invoke UTProject {"action":"inspect"}`，核对输出中的 `Adder/Adder.v` 和 `Adder/README.md`。确认无误后输入 `loop` 开始验证。任务已在运行时，直接接入该任务或从 Global 的 **Agents** 树打开。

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
  - 青色 `PROGRESS` 表示当前批次已通过，下一批已就绪。红色 `FAIL` 表示检查未通过，请查看具体缺项。绿色 `PASS` 表示本次检查通过。
  - 支持焦点与滚动控制。即使旧消息滚动清理，面板标题也始终保持为 `Message`；队列溢出和长行截断时会在正文中保留省略提示。

- Console（底部）
  - Output：命令与系统输出区域，支持分页浏览；旧记录清理时标题仍保持为 `Console`。
  - Input：命令输入行（默认提示符 `(UnityChip)`）。提供历史、补全，前台操作执行时显示转圈提示与活动命令。
  - Console 下方的状态栏显示运行时间、模型、后端、速率与空闲时间等摘要。

ToffeeUT 的阶段标题显示最近核对的数量，例如 `[场景: 86 | 矩阵: 156]`。编写用例时，`[场景: 43/86 | 本批: 3/10]` 表示 86 个启用场景中已有 43 个取得运行及所需比较证据，其中当前批次完成了 3 个。进度包含有实测依据的失败场景，实际结果看全量阶段的 PASS、FAIL 等统计。批次进入阶段时初始化，随后由 `Check` 和 `Complete` 更新。

普通 TUI 的阶段耗时每秒刷新一次；Super/Sub 页面在等待下一次远端状态同步时，也会基于最近一次快照估算当前活动阶段的耗时，断开连接后停止推进。已结束阶段的耗时保持固定，刷新阶段列表不会读取产物历史详情。

为保持界面流畅，消息和输出区采用分批渲染与有限缓冲：

- **刷新节奏**：消息每 0.1 秒分批渲染，每次最多处理 8,192 字符、128 个换行，其余积压内容在后续周期继续输出。
- **Message 缓冲**：最多保留 1,000 条已完成行和 65,536 字符；单行（含未换行内容）最多保留末尾 4,096 字符。
- **Console 缓冲**：回放最多保留 1,000 个片段和 65,536 字符，渲染区最多保留 1,000 行；单次直接写入最多显示末尾 8,192 字符和 128 行。
- **待显示队列**：最多缓存 262,144 字符和 4,000 个片段；超出上限时会保留最新内容并插入省略提示。

CLI 任务输入沿用与 LangChain 一致的简洁展示预览，发送给模型的仍是完整上下文；用户输入或文件正文中的 JSON 则保持原样显示。

上述限制仅作用于界面渲染和回放，模型上下文、`Check`/`Complete` 证据与原始操作结果都会完整保留。超过 64 KiB 的操作结果会在通知中给出查询入口；如果实例开启了 CMD API，可通过 `GET /api/operations/{operation_id}` 获取完整结果。受管任务的本机控制连接由启动器配置。要指定浏览器访问地址，启动时按[运行控制](10_runtime_control.md)设置 `--cmd-api`。

大量输出会分批显示，界面回滚历史也有限；能否从磁盘找回早期输出取决于运行时日志归档配置，测试日志位置见[运行排障](14_troubleshooting.md#卡顿与内存占用)。

## 操作与快捷键

**全局操作**

- 在 Single 或 Super 任务中，按 Enter 执行命令。`loop [说明]` 启动或继续模型循环，`pause` 请求在安全边界暂停，`stop` 结束实例。
- 子页按 Esc、输入 `back` 或点击 **Back** 返回一级。`q`、`quit`、`exit` 或 Ctrl+Q 在子页也只返回一级，在根页与点击 **Close TUI** 一样回到 Console。
- `Ctrl+C` 只请求取消当前会话正在执行的前台操作。空闲时保持界面打开。要暂停另一个终端启动的任务，使用 `pause`。
- Esc：
  - 若帮助面板已打开，关闭帮助面板；
  - Message 面板获焦时，退出手动滚动并返回末尾；
  - 关闭补全或退出翻页后，再按 Esc 才会从子页返回。根页保持原位。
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

直接用 `--ui tui` 或 `ucagent attach` 接入活动任务时，关闭 TUI 后也会回到 Console。输入 `tui` 重新打开当前任务根页，输入 `q` 断开连接。可用 `ucagent attach --path <任务目录>` 重新接入。TUI 中空回车不会重复上一条命令。详见[运行控制](10_runtime_control.md)。

## 命令与用法

- 普通命令：直接输入并回车，例如 `loop`、`task_status`、`current_tips` 和 `help`。
- 在任务中输入 `config_explain skill.enabled` 查看当前生效值及来源。它读取启动时解析的配置，不会重新加载文件。
- 历史命令：用 Up / Down 选择历史命令，再按 Enter 执行。
- 清屏：输入 `clear` 并回车，仅清空 Console Output（保留 Message 面板内容和日志文件）。
- 后台命令：命令末尾添加 `&` 可将该操作放到当前会话后台执行，完成后在 Output 提示；这种方式不会增加模型并发名额，Ctrl+C 也只作用于活动前台操作。 可在可写的 Single 或 Super 页面试用 `sleep 9 &`。Sub 页面发送的是补充指导，末尾的 & 会作为正文保留。
- 系统命令：必须显式使用 `shell <command>`；未知命令会直接报错（不支持直接执行 Python 表达式）。
- 活动操作显示在命令输入框上方；`list_demo_cmds` 展示配置中的示例命令。

命令 JSON 参数、服务启停、操作查询与实例关闭的完整说明见[运行控制](10_runtime_control.md)。

### 消息配置（messages_config）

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

Messages 和 Console Output 默认跟随最新内容。手动浏览后滚动到末尾可恢复跟随。

## 与 Web Master 协同使用

TUI 与 Web 并不冲突，可以根据场景搭配使用：

1. TUI 适合本地快速调试与细粒度命令输入。
2. Web Master 适合集群化观察、托管任务运维与远程协作。

协同建议：

1. 用 Launch 页面准备输入，按选定工作流启动任务。
2. 用 **Tasks** 页面跟踪启动与日志。
3. 进入 Agent 页面执行阶段批量控制与结果复盘。
4. 若该任务已有本地 Console/TUI，可在那里继续操作。`--web-terminal` 可与本地终端并用；用任务自己的 URL 区分浏览器会话。

托管任务的操作入口见 [Web Master 使用指南](07_web_master.md)。
